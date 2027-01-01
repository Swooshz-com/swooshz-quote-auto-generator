// Whole quotes in the real app, as staff make them (#390): upload, a canned AI reply, Quote Basis review, Confirm
// pricing, Output, Excel, PDF and the Dashboard. Every scenario compares quantities, prices, amounts and totals written
// here by hand with the screen, the saved quote and the rows read back from the Excel and PDF files themselves, and checks
// that both files show the customer, project number and payment terms that were typed, on the expected pages, and nothing else.
//
// Storage is live's own (database quotes on the disposable PostgreSQL service, object files) when
// SQAG_TEST_POSTGRES_HOST is set, and CI requires it; elsewhere a SQLite database stands in and the result says so.
// The PDF needs LibreOffice or Excel, as the app does. Synthetic data, loopback only, no paid AI.
//
// usage: node scripts/e2e-quote-flow.mjs [--only <scenario> | --shard <n> --of <legs>] [--list]
// CI runs the scenarios as legs side by side (--shard); --list prints the chosen scenarios and starts nothing.
import { SyntheticQuoteRun, assert, syntheticPdf } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow, cannedDraft, fingerprint, same } from "./lib/quote-flow-steps.mjs";
import { AnalysisCases, json } from "./lib/analysis-cases.mjs";
import { planLegs } from "./lib/scenario-legs.mjs";
import fs from "node:fs/promises";
import { parseArgs } from "node:util";

const FLOORS = "Synthetic Floors", RENTALS = "Synthetic Rentals", GRAPHICS = "Synthetic Graphics",
  LIGHTING = "Synthetic Lighting And AV", STRUCTURES = "Synthetic Structures";
// Lines the AI finds in the synthetic pricing reference, and lines it does not.
const carpet = (quantity) => ({ id: "carpet", section: FLOORS, text: "sqm synthetic carpet tile", quantity, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" });
const vinyl = (quantity) => ({ id: "vinyl", section: FLOORS, text: "sqm synthetic vinyl floor finish", quantity, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish" });
const chair = (quantity) => ({ id: "chair", section: RENTALS, text: "nos. synthetic cafe chair", quantity, unit: "nos", keyword: "synthetic-rentals-synthetic-cafe-chair" });
const table = (quantity) => ({ id: "table", section: RENTALS, text: "nos. synthetic round table", quantity, unit: "nos", keyword: "synthetic-rentals-synthetic-round-table" });
const banner = (quantity) => ({ id: "banner", section: GRAPHICS, text: "sqm synthetic hanging banner", quantity, unit: "sqm", keyword: "synthetic-graphics-synthetic-hanging-banner" });
const spotlight = (quantity) => ({ id: "spotlight", section: LIGHTING, text: "nos. synthetic spotlight 6 inch", quantity, unit: "nos", keyword: "synthetic-lighting-and-av-synthetic-spotlight-6-inch" });
const counter = (quantity) => ({ id: "counter", section: STRUCTURES, text: "Reception counter with timber top", quantity, unit: "nos" });
const partition = (quantity) => ({ id: "partition", section: STRUCTURES, text: "m length synthetic double side partition", quantity, unit: "m length", keyword: "synthetic-structures-synthetic-double-side-partition" });
const door = (quantity) => ({ id: "door", section: STRUCTURES, text: "Storage room door with lock", quantity, unit: "nos" });
const sign = (quantity) => ({ id: "sign", section: STRUCTURES, text: "Wall sign with company name", quantity, unit: "nos" });
const flagpole = (quantity) => ({ id: "flagpole", section: STRUCTURES, text: "Outdoor flagpole with base", quantity, unit: "nos" });
// The two service rows every new quote offers; ticked, they read Included.
const MANAGEMENT = ["Project management fee", "Lump sum for project management", "1 nos", "Included", "Included"];
const WASTE = ["Waste disposal", "Waste disposal / Recycling at production venue", "1 nos", "Included", "Included"];
const SERVICES = (pill) => ({
  "Matched:standard-project-management-fee": { "standard-project-management-fee": [pill, "1 nos."] },
  "Matched:standard-waste-disposal": { "standard-waste-disposal": [pill, "1 nos."] },
});
// What staff type for the customer, as both files must repeat it. Payment terms and notes are typed in every
// scenario but the interrupted analysis, which leaves them empty.
const DETAILS = { customer: "Synthetic Customer", project: "Synthetic Project", projectNumber: "SQ-E2E-1", date: "2026-03-02", printedDate: "02 March 2026",
  terms: ["50% synthetic deposit on confirmation", "Balance before handover"], notes: ["Prices hold for 30 days"] };
// A project number and a payment term that run over more than one line.
const OTHER_DETAILS = { customer: "Another Synthetic Customer", project: "Second Synthetic Project", projectNumber: "SQ-E2E-2026-LONG-PROJECT-NUMBER-0002",
  date: "2026-04-15", printedDate: "15 April 2026", notes: ["Prices hold for 14 days"],
  terms: ["Full synthetic payment is due on written confirmation of this quotation and before any production or booking of venue services starts on site by the appointed contractor"] };

// A quote of three printed pages: [words, quantity, unit, unit price, amount] under each section, priced
// from the reference. 1.1 with 36 sqm and 1.13 with 6 sqm read alike unless each is read as its own cell. 8.7 at 40.25 is
// 350.175, which as binary numbers falls below its half cent.
const LONG_QUOTE = {
  [FLOORS]: [
    ["sqm synthetic carpet tile", 36, "sqm", "14.40", "518.40"], ["sqm synthetic raised deck panel", 3, "sqm", "25.00", "75.00"],
    ["sqm synthetic vinyl floor finish", 4, "sqm", "10.40", "41.60"], ["m length synthetic floor trim", 5, "m length", "7.00", "35.00"],
    ["sqm synthetic reusable floor cover", 6, "sqm", "9.00", "54.00"], ["sqm synthetic cork flooring", 7, "sqm", "15.00", "105.00"],
    ["sqm synthetic rubber flooring", 8, "sqm", "15.00", "120.00"], ["sqm synthetic bamboo flooring", 9, "sqm", "15.00", "135.00"],
    ["sqm synthetic laminate flooring", 10, "sqm", "15.00", "150.00"], ["sqm synthetic felt flooring", 11, "sqm", "15.00", "165.00"],
    ["sqm synthetic grass flooring", 12, "sqm", "15.00", "180.00"], ["sqm synthetic marble flooring", 13, "sqm", "15.00", "195.00"],
    ["sqm synthetic slate flooring", 6, "sqm", "15.00", "90.00"],
  ],
  [STRUCTURES]: [
    ["m length synthetic wall rail", 7, "m length", "33.00", "231.00"], ["m length synthetic double side partition", 8.7, "m length", "40.25", "350.18"],
    ["m length synthetic meeting room panel", 9, "m length", "48.00", "432.00"], ["m synthetic box truss", 10, "m", "32.50", "325.00"],
    ["nos. synthetic rigging point", 11, "nos", "30.80", "338.80"],
  ],
  [GRAPHICS]: [
    ["sqm synthetic printed wall graphic", 12, "sqm", "21.00", "252.00"], ["nos. synthetic printed system panel", 13, "nos", "28.80", "374.40"],
    ["sets synthetic backlit letters", 14, "sets", "60.00", "840.00"], ["sqm synthetic hanging banner", 15, "sqm", "21.60", "324.00"],
    ["nos. synthetic counter decal", 16, "nos", "8.75", "140.00"],
  ],
  [LIGHTING]: [
    ["nos. synthetic spotlight 6 inch", 17, "nos", "14.30", "243.10"], ["nos. synthetic spotlight 3 inch", 18, "nos", "11.70", "210.60"],
    ["nos. synthetic 42 inch demo screen", 19, "nos", "72.00", "1,368.00"], ["nos. synthetic socket point", 20, "nos", "12.00", "240.00"],
  ],
  [RENTALS]: [
    ["nos. synthetic cafe chair", 22, "nos", "6.00", "132.00"], ["nos. synthetic round table", 23, "nos", "15.00", "345.00"],
    ["lot synthetic plant set", 24, "lot", "22.00", "528.00"], ["lot synthetic furniture package", 25, "lot", "36.00", "900.00"],
    ["nos. synthetic storage cabinet", 26, "nos", "21.60", "561.60"],
  ],
};
const longLines = Object.entries(LONG_QUOTE).flatMap(([section, lines]) => lines.map(([words, quantity, unit, price, amount]) => ({
  section, words, quantity, unit, price, amount,
  keyword: `${section} ${words.replace(/^(sqm|nos\.|m length|lot|sets) /, "")}`.toLowerCase().replace(/[^a-z0-9]+/g, "-") })));
// The floorings the synthetic pricing reference does not have, added to it: cost 10, sold at 15.
const extraFloorings = longLines.filter((line) => line.words.endsWith(" flooring")).map((line, index) => ({
  id: line.keyword, section: line.section, description: line.words, unit_hint: "sqm", internal_cost: 10, gst_multiplier: 1, markup_multiplier: 1.5,
  sale_unit_price: 15, default_quantity: 1, default_quote_amount: 15, category_order: 1, item_order: 50 + index,
  remarks: [], aliases: [], extra_values: [], match_terms: [], object_families: [],
}));

// One price from the reference, two that staff typed and one line they set to Included.
const mixedDraft = cannedDraft([carpet(36), vinyl(10), chair(4), door(1)]);
const mixedOutput = (price, amount, subtotal, total) => ({ subtotal, total, rows: [
  [FLOORS, "sqm synthetic carpet tile", "36 sqm", price, amount], [FLOORS, "sqm synthetic vinyl floor finish", "10 sqm", "11.00", "110.00"],
  [STRUCTURES, "Storage room door with lock", "1 nos", "500.00", "500.00"], [RENTALS, "nos. synthetic cafe chair", "4 nos", "Included", "Included"],
  MANAGEMENT, WASTE] });

// Makes that quote and its Excel.
async function mixedQuote(flow) {
  const { page, run } = flow;
  await run.buildToBasis(page, { details: DETAILS });
  await flow.decideLine("door", "Include");
  await run.tickOpenLines(page);
  await flow.idle();
  await flow.confirmPricing();
  await flow.typePrice("sqm synthetic vinyl floor finish", "11");
  await flow.typePrice("Storage room door with lock", "500");
  await flow.setIncluded("nos. synthetic cafe chair");
  await flow.checkOutput(mixedOutput("14.40", "518.40", "1,128.40", "1,229.96"));
  await flow.excel();
  await page.waitForTimeout(1500); // a changed price is saved a moment later
  await flow.idle();
}

// The check that the server still holds the whole quote as it does now, with its total and as generated.
async function keptOnServer(flow) {
  const id = await flow.quoteId();
  const saved = async () => (await flow.run.api(flow.page, "GET", `/api/quote-sessions/${id}`)).body.quote_session;
  const before = await saved();
  same([before.commercials.grand_total, before.status.quote_generated], [1229.96, true], "the finished quote is not saved with its total");
  return async (how) => {
    await flow.page.waitForTimeout(1500);
    const now = await saved();
    same(now.commercials, before.commercials, `${how} changed the quote's total on the server`);
    same(Object.keys(before).filter((key) => JSON.stringify(now[key]) !== JSON.stringify(before[key])), [], `${how} changed the quote on the server`);
  };
}

// The open page learns that the reference is no longer the quote's own: Download Excel is refused.
async function downloadRefused({ page }) {
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => !appIsBusy() && quoteCommercialReviewRequired(), null, { timeout: 60000 });
  await page.locator("#stepMessagePopupClose").click();
}

// Confirm Quotation Basis is refused for the same reason, and the finished quote stays finished.
async function confirmRefused({ page, run }) {
  await run.openPanel(page, "basis");
  await page.locator("#sideNextButton").click();
  await page.waitForFunction(() => !appIsBusy() && quoteCommercialReviewRequired(), null, { timeout: 60000 });
  await page.locator("#stepMessagePopupClose").click();
  same(await page.evaluate(() => [state.basisConfirmed, state.workflowStage]), [true, "completed"], "a refused Confirm left the finished quote unconfirmed");
}

// Re-Analyse is refused, by the server itself or with the answer given, and the finished quote stays finished.
async function analysisRefused({ page, run }, answer = null) {
  if (answer) await page.route("**/api/jobs", answer);
  await run.openPanel(page, "basis");
  await page.locator("#analyseAgainButton").click();
  await page.locator("#analysisConfirmStartButton").click();
  await page.waitForFunction(() => !appIsBusy() && !elements.stepMessagePopup.hidden, null, { timeout: 60000 });
  await page.locator("#stepMessagePopupClose").click();
  if (answer) await page.unroute("**/api/jobs", answer);
  same(await page.evaluate(() => [state.basisConfirmed, state.workflowStage]), [true, "completed"], "a refused Re-Analyse left the finished quote unconfirmed");
}

// Opens the quote and leaves it without changing anything: after a step tab, after a refresh, and by a new sign-in.
async function leftAlone(flow, id, kept) {
  const { page, run } = flow;
  await run.openDashboardQuote(page, id);
  await run.openPanel(page, "images");
  await flow.toDashboard();
  await kept("opening it from the Dashboard");
  await run.openDashboardQuote(page, id);
  await flow.refresh();
  await flow.refresh();
  await run.openPanel(page, "images");
  await flow.toDashboard();
  await kept("a refresh and Back to Dashboard");
  await run.openDashboardQuote(page, id);
  await page.context().clearCookies();
  await flow.signInAgain();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await kept("a new sign-in");
  await flow.checkCard(id, { subtotal: "1,128.40", total: "1,229.96" });
}

// What staff do change on such a quote is saved.
async function changeKnownDetails(flow, id) {
  const { page, run } = flow;
  await run.openDashboardQuote(page, id);
  await flow.refresh();
  await run.openPanel(page, "images");
  await page.locator("#knownDetails").fill("Synthetic details changed");
  await page.locator("#knownDetails").press("Tab");
  await flow.toDashboard();
  const { body } = await run.api(page, "GET", `/api/quote-sessions/${id}`);
  same(body.quote_session.draft_state.quoteDetails.project.known_details, "Synthetic details changed", "what staff changed is not saved");
}

// The older USD quote of `converted-amounts`. At 0.7391537: 14.40 is 10.64, 40.25 is 29.75 and 6.00 is 4.43. Its lines are
// 72.00, 350.18 and 126.00 or 132.00 in SGD.
const usdQuote = ([carpets, partitions, chairs], [subtotal, tax, total], { sqm = 5, chairCount = 22, prices = ["10.64", "29.75", "4.43"] } = {}) => ({
  rows: [
    [FLOORS, "sqm synthetic carpet tile", `${sqm} sqm`, prices[0], carpets],
    [STRUCTURES, "m length synthetic double side partition", "8.7 m length", prices[1], partitions],
    [RENTALS, "nos. synthetic cafe chair", `${chairCount} nos`, prices[2], chairs],
    MANAGEMENT, WASTE,
  ], subtotal, tax, total, currency: "USD", listPrices: ["14.40", "40.25", "6.00"], details: DETAILS, pages: 2,
});
const typeRate = async (page, rate) => {
  await page.locator("#quoteExchangeRate").fill(rate);
  await page.locator("#quoteExchangeRate").press("Tab");
};
// Built and confirmed on a page and a server that convert a whole line, as before #334.
const buildConvertedWhole = async (flow) => {
  await flow.run.beforeConvertedLines(true, flow.page);
  await flow.run.buildToBasis(flow.page, { details: DETAILS, atUpload: async () => {
    await flow.page.locator("#quoteCurrency").selectOption("USD");
    await typeRate(flow.page, "0.7391537");
  } });
  await flow.run.tickOpenLines(flow.page);
  await flow.confirmPricing();
};

// seconds: the slowest time over 21 green CI runs of 20 to 23 Dec 2026, which plans the legs; docs/testing-plan.md says how to refresh it.
const scenarios = {
  // One quote from upload to the Dashboard: each group's blocks, their tick and X, the booth box and the quantity boxes.
  "full-flow": {
    seconds: 19,
    draft: cannedDraft([carpet(36), vinyl(8), counter(2), chair(4), table(2), banner(6), spotlight(5)], { profile: "6m x 6m booth footprint, corner" }),
    async steps(flow) {
      const { page } = flow;
      await flow.checkCounts([0, 0, 0], "a new workspace's Dashboard is not empty");
      await flow.run.buildToBasis(page, { details: DETAILS });
      const booth = await page.locator("#basisReviewSurface .basis-visual-display li").allInnerTexts();
      assert(booth.includes("6m x 6m booth footprint, corner"), "Detected booth does not show the booth", booth);
      await flow.checkBasis({
        "Matched:synthetic-floors": { carpet: ["Confirm", "36 sqm"], vinyl: ["Confirm", "8 sqm"] },
        "Matched:synthetic-rentals": { chair: ["Confirm", "4 nos."], table: ["Confirm", "2 nos."] },
        "Matched:synthetic-graphics": { banner: ["Confirm", "6 sqm"] },
        "Matched:synthetic-lighting-and-av": { spotlight: ["Confirm", "5 nos."] },
        "Unmatched:synthetic-structures": { counter: ["AI Confirm", "2 nos."] },
        ...SERVICES("Confirm"),
      }, "Quote Basis does not group the analysed lines");
      // Each block's tick or X decides its own lines only.
      await flow.decideBlock("Matched", FLOORS, "Include");
      await flow.decideBlock("Matched", RENTALS, "Exclude");
      await flow.decideBlock("Unmatched", STRUCTURES, "Include");
      await flow.checkBasis({
        "Matched:synthetic-floors": { carpet: ["Include", "36 sqm"], vinyl: ["Include", "8 sqm"] },
        "Matched:synthetic-rentals": { chair: ["Exclude", "4 nos."], table: ["Exclude", "2 nos."] },
        "Matched:synthetic-graphics": { banner: ["Confirm", "6 sqm"] },
        "Matched:synthetic-lighting-and-av": { spotlight: ["Confirm", "5 nos."] },
        "Unmatched:synthetic-structures": { counter: ["AI Proposal", "2 nos."] },
        ...SERVICES("Confirm"),
      }, "a block's tick or X did not decide its own lines only");
      await flow.run.tickOpenLines(page);
      await flow.typeQuantity("carpet", "40.5");
      await flow.typeQuantity("spotlight", "7");
      await flow.confirmPricing();
      const quote = {
        rows: [
          [FLOORS, "sqm synthetic carpet tile", "40.5 sqm", "14.40", "583.20"],
          [FLOORS, "sqm synthetic vinyl floor finish", "8 sqm", "10.40", "83.20"],
          [STRUCTURES, "Reception counter with timber top", "2 nos", "-", "Price to be discussed"],
          [GRAPHICS, "sqm synthetic hanging banner", "6 sqm", "21.60", "129.60"],
          [LIGHTING, "nos. synthetic spotlight 6 inch", "7 nos", "14.30", "100.10"],
          MANAGEMENT, WASTE,
        ],
        subtotal: "896.10", tax: "80.65", total: "976.75", later: 1, details: DETAILS, pages: 2,
      };
      await flow.checkQuote(quote);
      const quoteId = await flow.quoteId();
      await flow.toDashboard();
      await flow.checkCounts([1, 1, 1], "the Dashboard does not count the generated quote");
      await flow.checkCard(quoteId, quote);
    },
  },

  // Every kind of price on one quote: from the reference, typed, Included, to be priced later, and X'd lines that never
  // print. Then one line gets its price later, and new files replace the old ones.
  "mixed-prices": {
    seconds: 34,
    draft: cannedDraft([carpet(36), vinyl(8), counter(2), flagpole(1), sign(1), door(1), banner(3.33), spotlight(5), chair(4)]),
    async steps(flow) {
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await flow.decideLine("counter", "Include");
      await flow.decideLine("flagpole", "Include");
      await flow.decideLine("sign", "Include");
      await flow.decideLine("door", "Exclude");
      await flow.decideLine("chair", "Exclude");
      await flow.run.tickOpenLines(flow.page);
      await flow.checkBasis({
        "Matched:synthetic-floors": { carpet: ["Include", "36 sqm"], vinyl: ["Include", "8 sqm"] },
        "Matched:synthetic-graphics": { banner: ["Include", "3.33 sqm"] },
        "Matched:synthetic-lighting-and-av": { spotlight: ["Include", "5 nos."] },
        "Matched:synthetic-rentals": { chair: ["Exclude", "4 nos."] },
        // Any line that shows no match to pick can be priced later (INT-SQAG-202612250015). So can the sign and the door: the
        // items they resemble are sold by the metre, so the page never offered those for 1 nos.
        "Unmatched:synthetic-structures": { counter: ["AI Proposal", "2 nos."], flagpole: ["AI Proposal", "1 nos."], sign: ["AI Proposal", "1 nos."],
          door: ["Exclude", "1 nos."] },
        ...SERVICES("Included"),
      }, "Quote Basis does not show the decided lines");
      await flow.confirmPricing();
      await flow.setIncluded("sqm synthetic vinyl floor finish");
      await flow.typePrice("nos. synthetic spotlight 6 inch", "12.35");
      await flow.typePrice("Wall sign with company name", "88.88");
      const rows = (flagpolePrice) => [
        [FLOORS, "sqm synthetic carpet tile", "36 sqm", "14.40", "518.40"],
        [FLOORS, "sqm synthetic vinyl floor finish", "8 sqm", "Included", "Included"],
        [STRUCTURES, "Reception counter with timber top", "2 nos", "-", "Price to be discussed"],
        [STRUCTURES, "Outdoor flagpole with base", "1 nos", ...flagpolePrice],
        [STRUCTURES, "Wall sign with company name", "1 nos", "88.88", "88.88"],
        [GRAPHICS, "sqm synthetic hanging banner", "3.33 sqm", "21.60", "71.93"],
        [LIGHTING, "nos. synthetic spotlight 6 inch", "5 nos", "12.35", "61.75"],
        MANAGEMENT, WASTE,
      ];
      await flow.checkQuote({ rows: rows(["-", "Price to be discussed"]), subtotal: "740.96", tax: "66.69", total: "807.65", later: 2, details: DETAILS, pages: 2, tablePages: 2 });
      await flow.typePrice("Outdoor flagpole with base", "1234.56");
      const priced = { rows: rows(["1,234.56", "1,234.56"]), subtotal: "1,975.52", tax: "177.80", total: "2,153.32", later: 1, details: DETAILS, pages: 2, tablePages: 2 };
      await flow.checkQuote(priced);
      const quoteId = await flow.quoteId();
      await flow.toDashboard();
      await flow.checkCounts([1, 1, 1], "the Dashboard does not count the quote once");
      await flow.checkCard(quoteId, priced);
    },
  },

  // Typed prices through Re and a new analysis: a typed or Included price stays with its line at the line's new size; a
  // line the new analysis words otherwise is asked about again and never takes the old price.
  "manual-prices-re-analysis": {
    seconds: 36,
    draft: cannedDraft([carpet(36), vinyl(8), counter(2), door(1), banner(6)]),
    async steps(flow) {
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await flow.decideLine("counter", "Include");
      await flow.decideLine("door", "Include");
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      await flow.typePrice("sqm synthetic carpet tile", "13");
      await flow.setIncluded("sqm synthetic vinyl floor finish");
      await flow.typePrice("Reception counter with timber top", "450");
      await flow.typePrice("Storage room door with lock", "380.5");
      await flow.revise("counter", "Make it 3 nos with a laminate top", { text: "Reception counter with laminate top", tag: null, quantity: 3, unit: "nos" });
      await flow.confirmPricing();
      await flow.checkQuote({
        rows: [
          [FLOORS, "sqm synthetic carpet tile", "36 sqm", "13.00", "468.00"],
          [FLOORS, "sqm synthetic vinyl floor finish", "8 sqm", "Included", "Included"],
          [STRUCTURES, "Reception counter with laminate top", "3 nos", "450.00", "1,350.00"],
          [STRUCTURES, "Storage room door with lock", "1 nos", "380.50", "380.50"],
          [GRAPHICS, "sqm synthetic hanging banner", "6 sqm", "21.60", "129.60"],
          MANAGEMENT, WASTE,
        ],
        subtotal: "2,328.10", tax: "209.53", total: "2,537.63", details: DETAILS, pages: 2,
      });
      await flow.analyseAgain(cannedDraft([carpet(42), vinyl(8), counter(2), door(1), banner(6), spotlight(5)]));
      const { "Unmatched:synthetic-structures": asked } = await flow.basis();
      assert(JSON.stringify(asked) === JSON.stringify({ counter: ["AI Confirm", "2 nos."] }), "the line worded otherwise is not asked about again", asked);
      // Confirm waits until every line is decided again (#569), then the lines are decided.
      await flow.confirmRefused();
      await flow.decideLine("counter", "Include");
      await flow.decideLine("door", "Include");
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      const rows = (counterPrice) => [
        [FLOORS, "sqm synthetic carpet tile", "42 sqm", "13.00", "546.00"],
        [FLOORS, "sqm synthetic vinyl floor finish", "8 sqm", "Included", "Included"],
        [STRUCTURES, "Reception counter with timber top", "2 nos", ...counterPrice],
        [STRUCTURES, "Storage room door with lock", "1 nos", "380.50", "380.50"],
        [GRAPHICS, "sqm synthetic hanging banner", "6 sqm", "21.60", "129.60"],
        [LIGHTING, "nos. synthetic spotlight 6 inch", "5 nos", "14.30", "71.50"],
        MANAGEMENT, WASTE,
      ];
      await flow.checkOutput({ rows: rows(["-", "Price to be discussed"]), subtotal: "1,127.60", total: "1,229.08", later: 1 });
      await flow.typePrice("Reception counter with timber top", "500");
      await flow.checkQuote({ rows: rows(["500.00", "1,000.00"]), subtotal: "2,127.60", tax: "191.48", total: "2,319.08", details: DETAILS, pages: 2 });
    },
  },

  // A copy has its own files with its source's prices, and its source still has its own: reopened, it holds the same saved
  // prices and gives both its files again. An admin then changes prices in the pricing reference: the finished quote keeps
  // the prices it was sent with, and a new quote in the browser left open takes the prices as they are by the time it is
  // priced, also one changed while its Upload step is filled in, to a cost whose price lands on exactly half a cent
  // (1.15 x 1.3) and rounds up. A copy made after the changes holds the finished quote's rows without its catalogue prices,
  // and Confirm gives them the new ones. With the reference in another currency a copy is refused, and leaves nothing behind.
  "duplicate-and-changed-reference": {
    seconds: 85,
    draft: cannedDraft([carpet(36), counter(2), banner(6), spotlight(5)]),
    async steps(flow) {
      const build = async (details, atUpload) => {
        await flow.run.buildToBasis(flow.page, { details, atUpload });
        await flow.decideLine("counter", "Include");
        await flow.run.tickOpenLines(flow.page);
        await flow.confirmPricing();
        await flow.typePrice("Reception counter with timber top", "450");
      };
      const rows = (carpetPrice, spotlightPrice) => [
        [FLOORS, "sqm synthetic carpet tile", "36 sqm", ...carpetPrice],
        [STRUCTURES, "Reception counter with timber top", "2 nos", "450.00", "900.00"],
        [GRAPHICS, "sqm synthetic hanging banner", "6 sqm", "21.60", "129.60"],
        [LIGHTING, "nos. synthetic spotlight 6 inch", "5 nos", ...spotlightPrice],
        MANAGEMENT, WASTE,
      ];
      const before = { rows: rows(["14.40", "518.40"], ["14.30", "71.50"]), subtotal: "1,619.50", tax: "145.76", total: "1,765.26", details: DETAILS, pages: 2 };
      const after = { rows: rows(["18.00", "648.00"], ["1.50", "7.50"]), subtotal: "1,685.10", tax: "151.66", total: "1,836.76", details: OTHER_DETAILS, pages: 2 };
      await build(DETAILS);
      await flow.checkQuote(before);
      const sourceId = await flow.quoteId();
      await flow.toDashboard();
      const copyId = await flow.duplicate(sourceId);
      await flow.toDashboard();
      await flow.checkCounts([2, 1, 1], "the copy has files before it is generated");
      await flow.run.openDashboardQuote(flow.page, copyId);
      await flow.checkQuote(before);
      await flow.toDashboard();
      await flow.checkCounts([2, 2, 2], "the Dashboard does not count the copy's own files");
      await flow.run.openDashboardQuote(flow.page, sourceId);
      await flow.checkQuote(before);
      await flow.toDashboard();
      await flow.checkCounts([2, 2, 2], "reopening the source changed the Dashboard's counts");

      // This browser stays open from here on, through every change of the pricing reference.
      await flow.openBrowser();
      await flow.changeReferenceCost("sqm synthetic carpet tile", "15");
      // The finished quote asks for its pricing review as soon as it is opened, as on a page loaded now, and shows no catalogue
      // price until then. Opening it saves nothing: the Dashboard, and the copy made below, still have its own prices.
      const reviewSaves = await flow.savesOf(() => flow.run.openDashboardQuote(flow.page, sourceId));
      const said = await flow.page.locator("#stepMessagePopupMessages").innerText();
      assert(said.startsWith("Pricing review required: the pricing reference changed after this quote took its prices."), "a quote whose reference changed does not say so when it is opened", said);
      same([reviewSaves, (await flow.output()).rows], [[], before.rows.map((row) => /synthetic/.test(row[1]) ? [...row.slice(0, 3), "???", "???"] : row)],
        "a quote whose reference changed does not open for its review");
      await flow.toDashboard();
      await flow.checkCard(sourceId, before);
      await build(OTHER_DETAILS, () => flow.changeReferenceCost("nos. synthetic spotlight 6 inch", "1.15"));
      await flow.checkQuote(after);
      await flow.toDashboard();

      const laterCopyId = await flow.duplicate(sourceId);
      await flow.toDashboard();
      // The finished quotes still count as generated, and keep the files they were issued with (#167 row 12).
      await flow.checkCounts([4, 3, 3], "the copy made after the change, or its source, is counted wrongly");
      await flow.run.openDashboardQuote(flow.page, laterCopyId);
      const copied = await flow.page.evaluate(() => state.outputRows.map((row) => [row.description, row.effective_unit_price ?? ""]));
      assert(JSON.stringify(copied) === JSON.stringify(before.rows.map(([, words]) => [words, words.startsWith("Reception") ? 450 : ""])),
        "the copy does not hold its source's rows without its catalogue prices", copied);
      await flow.nextToOutput();
      await flow.checkQuote({ ...after, details: DETAILS });
      await flow.toDashboard();
      await flow.checkCard(sourceId, before);

      await flow.changeReference({ currency: "USD" });
      await flow.duplicateRefused(sourceId, "the pricing reference now uses another currency than this quote.");
      await flow.checkCounts([4, 4, 4], "a refused duplicate changed the Dashboard's counts");
    },
  },

  // The tax of a quote that takes a changed pricing reference is the reference's as it is then, also when the tax is all
  // that changed, in a browser left open, with Upload filled in and for a copy: the customer's Excel adds up with it. A
  // tax staff typed stays, and the page asks to check it. With the references not read, no copy is made.
  "changed-reference-tax": {
    seconds: 72,
    draft: cannedDraft([carpet(36)]),
    async steps(flow) {
      const build = async ({ beforeAnalysis, ...options } = {}) => {
        await flow.run.buildToBasis(flow.page, { details: DETAILS, startAnalysis: !beforeAnalysis, ...options });
        if (beforeAnalysis) {
          await beforeAnalysis();
          await flow.page.locator("#analysisConfirmStartButton").click();
          await flow.run.basisReady(flow.page);
        }
        await flow.run.tickOpenLines(flow.page);
        await flow.confirmPricing();
      };
      const quote = (rate, price, subtotal, tax, total) => ({
        rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", price, subtotal], MANAGEMENT, WASTE],
        subtotal, tax, total, taxName: `GST ${rate}%`, details: DETAILS, pages: 2 });
      const taxOnPage = async (expected, message) => {
        const shown = await flow.page.locator("#quoteTaxRate").inputValue();
        assert(shown === expected, message, { shown, expected });
      };
      const copyOf = async (quoteId, onceOpen = async () => {}) => {
        const copyId = await flow.duplicate(quoteId);
        await onceOpen();
        await flow.run.openDashboardQuote(flow.page, copyId);
        await flow.nextToOutput();
      };

      const finished = quote(9, "14.40", "518.40", "46.66", "565.06");
      await build();
      await flow.checkQuote(finished, ["xlsx"]);
      const finishedId = await flow.quoteId();
      await flow.toDashboard();

      // New Quote in the browser left open, then the tax alone changes with Upload filled in, and again before the analysis.
      await flow.openBrowser();
      await flow.changeReference({ taxRate: 0.1, cost: 16 });
      await build({ atUpload: async () => {
        await flow.idle();
        await taxOnPage("10", "a new quote in an open browser keeps the old tax");
        await flow.changeReference({ taxRate: 0.105 });
      }, beforeAnalysis: async () => {
        await flow.idle();
        await taxOnPage("10.5", "a quote keeps the tax of before its Upload step was saved");
        await flow.changeReference({ taxRate: 0.11 });
      } });
      const later = quote(11, "19.20", "691.20", "76.03", "767.23");
      await flow.checkQuote(later, ["xlsx"]);
      const laterId = await flow.quoteId();
      await flow.toDashboard();

      // A copy of the first quote, whose prices changed too, and one of the second, where only the tax did.
      await copyOf(finishedId);
      await flow.checkQuote(later, ["xlsx"]);
      await flow.toDashboard();
      await flow.changeReference({ taxRate: 0.12 });
      // With the pricing references not read the copy would keep the old tax: none is made, and Duplicate works once they are.
      await flow.page.route("**/api/profiles", (route) => route.fulfill({ status: 502, contentType: "text/html", body: "Bad gateway" }));
      await flow.duplicateRefused(laterId, "the pricing references could not be read.", { beforeRefresh: () => flow.page.unroute("**/api/profiles") });
      await copyOf(laterId);
      await flow.checkQuote(quote(12, "19.20", "691.20", "82.94", "774.14"), ["xlsx"]);
      await flow.toDashboard();
      await flow.checkCard(finishedId, finished);
      await flow.checkCard(laterId, later);

      // A tax staff typed stays when the reference's changes, in the quote and in its copy, and they are asked to check it.
      // In a browser of its own: one sends at most 30 quote saves a minute.
      await flow.openBrowser();
      const checkTax = () => flow.page.locator("#stepMessagePopupMessages").getByText("Check the quote's commercial details first.").waitFor();
      let asked;
      await build({ atUpload: async () => {
        await flow.idle();
        await flow.page.locator("#quoteTaxRate").fill("8");
        await flow.page.locator("#quoteTaxRate").press("Tab");
        await flow.idle();
        await flow.changeReference({ taxRate: 0.13 });
        asked = checkTax();
      } });
      await asked;
      const typed = quote(8, "19.20", "691.20", "55.30", "746.50");
      await flow.checkQuote(typed, ["xlsx"]);
      const typedId = await flow.quoteId();
      await flow.toDashboard();
      await copyOf(typedId, checkTax);
      await flow.checkOutput(typed);
      await flow.toDashboard();

      // Also when the page was refreshed before the analysis.
      await flow.openBrowser();
      await build({ atUpload: async () => {
        await flow.idle();
        await flow.page.locator("#quoteTaxRate").fill("8");
        await flow.page.locator("#quoteTaxRate").press("Tab");
      }, beforeAnalysis: async () => {
        await flow.idle();
        await flow.changeReference({ taxRate: 0.14 });
        await flow.page.reload();
        await flow.page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
        asked = checkTax();
      } });
      await asked;
      await flow.checkOutput(typed);
    },
  },

  // The pricing reference is replaced with one in another currency while a quote is open: the quote asks for a review, and
  // once staff choose the reference again its new prices are in the new currency, on screen and in the customer's Excel. A
  // currency or exchange rate staff typed stays, and the page asks to check it.
  "changed-reference-currency": {
    seconds: 29,
    draft: cannedDraft([carpet(36)]),
    async steps(flow) {
      const start = () => flow.page.locator("#analysisConfirmStartButton").click();
      const toOutput = async () => {
        await flow.run.basisReady(flow.page);
        await flow.run.tickOpenLines(flow.page);
        await flow.confirmPricing();
      };
      const quote = { rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", "19.20", "691.20"], MANAGEMENT, WASTE],
        subtotal: "691.20", tax: "62.21", total: "753.41", details: DETAILS, pages: 2 };

      // From SGD to USD, with a company profile loaded and the analysis about to start.
      await flow.run.buildToBasis(flow.page, { details: DETAILS, startAnalysis: false });
      await flow.idle();
      await flow.changeReference({ currency: "USD", cost: 16 });
      await start();
      await flow.chooseReferenceAgain();
      await start();
      await toOutput();
      await flow.checkQuote({ ...quote, currency: "USD" }, ["xlsx"]);
      const dollarId = await flow.quoteId();
      await flow.toDashboard();
      await flow.checkCard(dollarId, { ...quote, currency: "USD" });

      // From USD to EUR while Upload is filled in, with no company profile loaded.
      await flow.openBrowser();
      let chosenAgain;
      await flow.run.buildToBasis(flow.page, { details: DETAILS, loadCompany: false, atUpload: async () => {
        await flow.idle();
        await flow.changeReference({ currency: "EUR" });
        await flow.page.locator("#sideNextButton").click();
        await flow.chooseReferenceAgain();
        await flow.page.locator("#analysisConfirmCancelButton").click();
        chosenAgain = await flow.page.locator("#quoteCurrency").inputValue();
      } });
      assert(chosenAgain === "EUR", "the quote keeps the old currency beside the new prices", chosenAgain);
      await toOutput();
      await flow.checkOutput({ ...quote, currency: "EUR" });
      const { totals } = await flow.readFile("xlsx", await flow.excel());
      const currencies = totals.map((row) => row.currency);
      assert(JSON.stringify(currencies) === JSON.stringify(["EUR", "EUR", "EUR"]), "the Excel file is not in the reference's currency", totals);

      // From EUR to USD on a quote with its lines at Output, the page still holding the reference as it was: Download Excel
      // is refused, and choosing it again works at once, with no refresh (PR 656 G2 L6). Its carpet takes the new price in USD; its Included rows stay
      // Included, as they hold no price of any currency (row 55).
      await flow.openBrowser();
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await toOutput();
      await flow.changeReference({ currency: "USD" });
      await flow.page.locator("#sideDownloadButton").click();
      await flow.chooseReferenceAgain();
      const withLines = await flow.page.evaluate(() => ({ currency: elements.quoteCurrency.value, review: quoteCommercialReviewRequired(), lines: state.lineItems.length }));
      assert(withLines.currency === "USD" && !withLines.review && withLines.lines > 0, "choosing the changed reference again on a quote with lines needs a refresh", withLines);
      await flow.nextToOutput();
      const shown = await flow.output();
      assert(JSON.stringify(shown.rows) === JSON.stringify(quote.rows)
        && /^USD /.test(shown.cards.Subtotal), "the quote chosen again with lines is not in the new currency", shown);
    },
  },

  // The reference's cost changes before the first Confirm, then again on a finished quote: each time the steps the page
  // gives end on the new price. Then the reference is deleted while the quote is open: a refresh opens the quote with the
  // reference to choose, shows no old price and saves nothing by itself, and another reference can be chosen (#250).
  "changed-then-deleted-reference": {
    seconds: 20, // 14 in its first CI run, with room for a slow one
    draft: cannedDraft([carpet(36)]),
    async steps(flow) {
      const { page, run } = flow;
      const quote = (price, subtotal, tax, total) => ({ rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", price, subtotal], MANAGEMENT, WASTE],
        subtotal, tax, total, details: DETAILS, pages: 2 });
      await run.buildToBasis(page, { details: DETAILS });
      await run.tickOpenLines(page);
      await flow.idle();
      await flow.changeReference({ cost: 16 });
      await run.confirm(page, { goOn: false });
      await flow.chooseReferenceAgain();
      await flow.confirmPricing();
      await flow.checkQuote(quote("19.20", "691.20", "62.21", "753.41"));

      await flow.changeReference({ cost: 20 });
      await page.locator("#sideDownloadButton").click();
      await flow.chooseReferenceAgain();
      // Straight to Output instead of by Confirm: the page names the button that brings in the new prices.
      await run.openPanel(page, "output");
      const waits = "The pricing reference changed. On the Quote Basis step, press Confirm Quotation Basis to bring in its new prices.";
      same(await page.locator("#sideDownloadButton").getAttribute("title"), waits, "Download Excel does not say where the new prices come from");
      await page.locator("#sideDownloadButton").click({ force: true });
      const told = await page.locator("#stepMessagePopupMessages").innerText();
      assert(told.includes(waits), "the message on Output does not say where the new prices come from", told);
      await page.locator("#stepMessagePopupClose").click();
      await run.openPanel(page, "basis");
      await flow.confirmPricing();
      await flow.checkQuote(quote("24.00", "864.00", "77.76", "941.76"), ["xlsx"]);

      const { body: { pricing_reference: reference, save_revision: revision } } = await run.api(page, "GET", "/api/settings/pricing-references/synthetic-reference?source=company");
      const other = await run.api(page, "POST", "/api/settings/pricing-references", { id: "other-reference", label: "Other Reference",
        tax: reference.tax, currency: "SGD", items: reference.items });
      assert(other.status === 200, "the second pricing reference was not saved", other);
      const gone = await run.api(page, "DELETE", `/api/settings/pricing-references/synthetic-reference?source=company&save_revision=${encodeURIComponent(revision)}`, {});
      assert(gone.status === 200, "the pricing reference was not deleted", gone);
      const id = await flow.quoteId();
      const saved = async () => (await run.api(page, "GET", `/api/quote-sessions/${id}`)).body.quote_session.draft_state;
      const before = await saved();
      await flow.refresh();
      await flow.idle();
      same(await page.evaluate(() => [state.activeAppView, state.activeSidePanel, elements.profileSelect.value, elements.profileSelect.selectedOptions[0]?.text]),
        ["quote", "images", "", "Choose a pricing reference"], "a quote whose reference was deleted does not open with the reference to choose");
      await page.locator("#sideNextButton").click({ force: true });
      const words = await page.locator("#stepMessagePopupMessages").innerText();
      assert(words.includes("this quote's pricing reference is no longer available."), "the page does not say that the reference is gone", words);
      await page.locator("#stepMessagePopupClose").click();
      const old = await page.evaluate(() => [document.body.innerText, ...[...document.querySelectorAll("input")].map((input) => input.value)]
        .join(" ").match(/24\.00|864\.00|941\.76/g));
      same(old, null, "a price of the deleted reference is still shown");
      same(await saved(), before, "opening the quote changed what the server keeps of it");

      await page.locator("#profileSelect").selectOption("company::other-reference");
      await page.locator("#sideNextButton").click();
      await page.locator("#confirmQuoteDependencyChangeButton").click();
      // The old results are cleared, so Upload goes on to ask for a new analysis.
      await page.locator("#analysisConfirmCancelButton").click({ timeout: 60000 });
      await flow.idle();
      same(await page.evaluate(() => [state.activeSidePanel, state.pricingReferenceId, quoteCommercialReviewRequired(), elements.clientName.value.trim(), state.images.length > 0]),
        ["images", "other-reference", false, DETAILS.customer, true], "another reference cannot be chosen, or what was typed is lost");
    },
  },

  // A finished quote whose Re-Analyse or Confirm is refused, or whose reference changed and that is opened, refreshed, signed
  // in to again and left with nothing changed: the server keeps all of it. What staff then change is saved, and Output names
  // Confirm for the price it lacks (#250).
  "changed-reference-left-alone": {
    seconds: 44, // 39 in its first CI run with the refused Re-Analyses, with room for a slow one
    draft: mixedDraft,
    async steps(flow) {
      const { page, run } = flow;
      await mixedQuote(flow);
      const id = await flow.quoteId();
      await analysisRefused(flow, json(429, { status: "blocked", errors: ["Too many requests. Please wait and try again."], error_code: "RATE_LIMITED" }));
      const other = await flow.secondBrowser(id);
      await flow.changeReference({ cost: 20 });
      const kept = await keptOnServer(flow);
      await analysisRefused(other);
      await other.toDashboard();
      await other.page.context().close();
      await kept("a refused Re-Analyse");
      await confirmRefused(flow);
      await kept("a refused Confirm Quotation Basis");
      await flow.refresh();
      await flow.toDashboard();
      await kept("a refresh after a refused Confirm");
      await leftAlone(flow, id, kept);

      await changeKnownDetails(flow, id);
      await run.openDashboardQuote(page, id);
      await run.openPanel(page, "images");
      await page.locator("#profileSelect").selectOption("company::synthetic-reference");
      await page.locator("#sideNextButton").click();
      await page.waitForFunction(() => !appIsBusy() && state.activeSidePanel === "basis", null, { timeout: 60000 });
      await flow.idle();
      await flow.refresh();
      await run.openPanel(page, "output");
      same(await page.locator("#sideDownloadButton").getAttribute("title"),
        "The pricing reference changed. On the Quote Basis step, press Confirm Quotation Basis to bring in its new prices.",
        "Download Excel asks for prices that Confirm brings in");
      await run.openPanel(page, "basis");
      await flow.confirmPricing();
      await flow.checkOutput(mixedOutput("24.00", "864.00", "1,474.00", "1,606.66"));
    },
  },

  // The same with the reference deleted. Then an admin adds it again under the same name: the prices staff typed and what
  // they set to Included are still there once it is chosen (#250).
  "deleted-reference-left-alone": {
    seconds: 36, // 33 at the slowest of its first three CI runs, with room for a slow one
    draft: mixedDraft,
    async steps(flow) {
      const { page, run } = flow;
      await mixedQuote(flow);
      const id = await flow.quoteId();
      const route = "/api/settings/pricing-references";
      const { body: { pricing_reference: reference, save_revision: revision } } = await run.api(page, "GET", `${route}/synthetic-reference?source=company`);
      const add = async (reference_id, label) => {
        const added = await run.api(page, "POST", route, { id: reference_id, label, tax: reference.tax, currency: reference.currency, items: reference.items });
        assert(added.status === 200, "the pricing reference was not added", added);
      };
      await add("other-reference", "Other Reference");
      const gone = await run.api(page, "DELETE", `${route}/synthetic-reference?source=company&save_revision=${encodeURIComponent(revision)}`, {});
      assert(gone.status === 200, "the pricing reference was not deleted", gone);
      const kept = await keptOnServer(flow);
      await downloadRefused(flow);
      await flow.toDashboard();
      await kept("Back to Dashboard after a refused Download Excel");
      await leftAlone(flow, id, kept);

      await changeKnownDetails(flow, id);
      await run.openDashboardQuote(page, id);
      await flow.refresh();
      await add("synthetic-reference", reference.label);
      await flow.refresh();
      await run.openPanel(page, "images");
      await page.locator("#profileSelect").selectOption("company::synthetic-reference");
      await page.locator("#sideNextButton").click();
      await page.waitForFunction(() => !appIsBusy() && state.activeSidePanel === "basis", null, { timeout: 60000 });
      await flow.idle();
      await run.openPanel(page, "basis");
      await flow.confirmPricing();
      await flow.checkOutput(mixedOutput("14.40", "518.40", "1,128.40", "1,229.96"));
    },
  },

  // A long quote of four pages: its price table runs over three, its totals are on the fourth, and both files hold them all.
  "several-pages": {
    seconds: 26,
    draft: cannedDraft(longLines.map(({ section, words, quantity, unit, keyword }, index) => ({ id: "line-" + index, section, text: words, quantity, unit, keyword }))),
    catalogueItems: extraFloorings,
    async steps(flow) {
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      for (const section of Object.keys(LONG_QUOTE)) await flow.decideBlock("Matched", section, "Include");
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      await flow.checkQuote({
        rows: [...longLines.map(({ section, words, quantity, unit, price, amount }) => [section, words, `${quantity} ${unit}`, price, amount]), MANAGEMENT, WASTE],
        subtotal: "9,999.68", tax: "899.97", total: "10,899.65", details: DETAILS, pages: 4, tablePages: 3,
      });
    },
  },

  // A tax, currency or rate changed on Upload shows on Output at once, also when staff go there by the step list: the Total
  // card, the price columns and the Excel agree, and no other currency is left beside them. Opening Output saves nothing.
  // The price staff typed stays as it is through all of it (#209).
  "commercials-on-output": {
    seconds: 40, // 38 in its first CI run with the steps of #260, with room for a slow one
    draft: cannedDraft([carpet(36)]),
    async steps(flow) {
      const quote = (rate, tax, total) => ({ rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", "25.00", "900.00"], MANAGEMENT, WASTE],
        subtotal: "900.00", tax, total, taxName: `GST ${rate}%`, details: DETAILS, pages: 2 });
      const onUpload = async (change) => {
        await flow.run.openPanel(flow.page, "images");
        await change();
        await flow.idle();
        await flow.run.openPanel(flow.page, "output");
      };
      const type = async (selector, value) => {
        await flow.page.locator(selector).fill(value);
        await flow.page.locator(selector).press("Tab");
      };
      const version = () => flow.page.evaluate(() => state.pricingDraftVersion);

      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();

      // Another currency at a rate typed on Upload, and back: prices, amounts and totals change together. Back in the
      // currency of its pricing reference the rate is 1 without staff typing it, in the files too, and the rate typed for
      // the other currency is there again when they choose that one again (#260).
      const inCurrency = (currency) => onUpload(() => flow.page.locator("#quoteCurrency").selectOption(currency));
      const priced = (price, subtotal, total, currency) => ({ rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", price, subtotal], MANAGEMENT, WASTE], subtotal, total, currency });
      await onUpload(async () => {
        await flow.page.locator("#quoteCurrency").selectOption("AUD");
        await type("#quoteExchangeRate", "3");
      });
      await flow.checkOutput(priced("43.20", "1,555.20", "1,695.17", "AUD"));
      await inCurrency("SGD");
      await flow.checkQuote({ ...priced("14.40", "518.40", "565.06", "SGD"), tax: "46.66", details: DETAILS, pages: 2 });
      await inCurrency("AUD");
      await flow.checkOutput(priced("43.20", "1,555.20", "1,695.17", "AUD"));
      await inCurrency("SGD");
      await flow.checkOutput(priced("14.40", "518.40", "565.06", "SGD"));

      await flow.typePrice("sqm synthetic carpet tile", "25");
      await flow.checkOutput(quote(9, "81.00", "981.00"));
      const quoteId = await flow.quoteId();
      await flow.toDashboard();

      // The reference changes its tax and its costs, and staff choose it again.
      await flow.changeReference({ taxRate: 0.2, cost: 16 });
      await flow.openBrowser();
      await flow.run.openDashboardQuote(flow.page, quoteId);
      await flow.chooseReferenceAgain();
      await flow.run.openPanel(flow.page, "output");
      await flow.checkQuote(quote(20, "180.00", "1,080.00"), ["xlsx"]);

      // Another tax typed on Upload. Leaving Output and coming back saves nothing.
      await onUpload(() => type("#quoteTaxRate", "8"));
      await flow.checkOutput(quote(8, "72.00", "972.00"));
      await flow.idle();
      const saved = await version();
      await flow.run.openPanel(flow.page, "quote_company");
      const saves = await flow.savesOf(() => flow.run.openPanel(flow.page, "output"));
      same([saves, await version()], [[], saved], "opening Output saved the quote");

      // The reference itself goes to another currency: nothing on Output still reads in the old one.
      await flow.toDashboard();
      await flow.openBrowser();
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      await flow.checkOutput(priced("19.20", "691.20", "829.44", "SGD"));
      const otherId = await flow.quoteId();
      await flow.toDashboard();
      await flow.changeReference({ currency: "USD" });
      await flow.openBrowser();
      await flow.run.openDashboardQuote(flow.page, otherId);
      await flow.chooseReferenceAgain();
      await flow.run.openPanel(flow.page, "output");
      const words = await flow.page.evaluate(() => ["#matchSummary", "#pricingTableWrap thead"].map((part) => document.querySelector(part).innerText));
      same(words.map((text) => [...new Set(text.match(/\b(?:SGD|USD|AUD)\b/g))]), [["USD"], ["USD"]], "Output mixes two currencies");
    },
  },

  // A finished quote whose pricing reference has another tax by now says so when it is opened, from the Dashboard and after
  // a refresh. Nothing else happens: its totals, its Excel and its saved state stay as they are. A tax staff typed, the same
  // tax, and another user's quote opened for reading say nothing (#209).
  "opened-after-tax-change": {
    seconds: 42, // 31 in its first CI run with the steps of #260, 9 for the read that gets no answer (#209), and room for a slow one
    draft: cannedDraft([carpet(36)]),
    async steps(flow) {
      const quote = (rate, tax, total) => ({ rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", "14.40", "518.40"], MANAGEMENT, WASTE],
        subtotal: "518.40", tax, total, taxName: `GST ${rate}%`, details: DETAILS, pages: 2 });
      const build = async (on, atUpload) => {
        await on.run.buildToBasis(on.page, { details: DETAILS, atUpload });
        await on.run.tickOpenLines(on.page);
        await on.confirmPricing();
        const id = await on.quoteId();
        await on.toDashboard();
        return id;
      };
      const said = (on) => on.page.evaluate(() => stepMessagePopup.isOpen() ? document.querySelector("#stepMessagePopupMessages").innerText.trim() : "");
      const open = async (on, id) => {
        await on.run.openDashboardQuote(on.page, id);
        return said(on);
      };
      const NOW_8 = "This quote uses GST 9%. Its pricing reference now has GST 8%. Change it on Upload if this quote should use the new tax.";
      const finished = quote(9, "46.66", "565.06");

      await flow.openBrowser();
      const ownId = await build(flow);
      const typedId = await build(flow, async () => {
        await flow.idle();
        await flow.page.locator("#quoteTaxRate").fill("7");
        await flow.page.locator("#quoteTaxRate").press("Tab");
      });
      const operator = new QuoteFlow(flow.run, await flow.run.signedInPage({ operator: true, address: "203.0.113.3" }));
      const othersId = await build(operator);
      same(await open(flow, ownId), "", "a quote with its reference's tax says something when it is opened");
      const version = await flow.page.evaluate(() => state.pricingDraftVersion);
      await flow.toDashboard();

      // Only the tax changes, with the Dashboard left open in both browsers.
      await flow.changeReference({ taxRate: 0.08 });
      const saves = await flow.savesOf(async () => same(await open(flow, ownId), NOW_8, "a quote opened after its reference's tax changed does not say so"));
      same([saves, await flow.page.evaluate(() => [state.pricingDraftVersion, quoteCommercialReviewRequired()])], [[], [version, false]], "opening the quote changed it");
      await flow.run.openPanel(flow.page, "output");
      await flow.checkQuote(finished, ["xlsx"]);
      await flow.refresh();
      await flow.idle();
      same(await said(flow), NOW_8, "a refreshed quote does not say that its reference's tax changed");
      await flow.checkOutput(finished);
      await flow.toDashboard();
      same([await open(operator, othersId)], [NOW_8], "staff's own quote does not say that its reference's tax changed");

      // With the references not read, the quote opens all the same.
      await flow.page.route("**/api/profiles", (route) => route.fulfill({ status: 502, contentType: "text/html", body: "Bad gateway" }));
      same(await open(flow, ownId), "", "a quote opened with the pricing references not read says something about them");
      await flow.checkOutput(finished);
      await flow.toDashboard();
      await flow.page.unroute("**/api/profiles");
      const unanswered = [];
      await flow.page.route("**/api/profiles", (route) => { unanswered.push(route); });
      same(await open(flow, ownId), "", "a quote opened while the pricing references get no answer says something about them");
      await flow.checkOutput(finished);
      same(unanswered.length, 1, "the pricing references were not asked for once");
      // An answer that comes after all changes nothing on the open quote.
      await unanswered[0].continue();
      await flow.page.unroute("**/api/profiles");
      await flow.page.waitForTimeout(1000);
      same(await said(flow), "", "a late answer about the pricing references says something on the open quote");
      await flow.checkOutput(finished);
      await flow.toDashboard();
      same(await open(flow, typedId), "", "a quote whose tax staff typed says that its reference's tax changed");
      await flow.toDashboard();
      same(await open(flow, othersId), "", "another user's quote, opened for reading, says that its reference's tax changed");
      assert(await flow.page.evaluate(() => state.quoteViewOnly), "another user's quote is not opened for reading");
      await flow.toDashboard();
      await operator.page.context().close();

      // The first quote as a page from before #260 saved it: staff typed 1.35 in the currency of its own reference, so its
      // carpet, still at its catalogue price, was 518.40 x 1.35 = 699.84. It opens at a rate of 1, says so beside the tax
      // and saves nothing; its files are then made at 1.
      await flow.page.route("**/api/quote-sessions", (route) => {
        const body = route.request().method() === "POST" ? route.request().postDataJSON() : null;
        const draft = body?.draft_state;
        if (!draft) return route.fallback();
        draft.quoteDetails.exchange_rate = 1.35;
        Object.assign(draft.quoteCommercialTouched, { quoteCurrency: true, quoteExchangeRate: true });
        for (const row of draft.outputRows) if (row.approved_quote_amount === 518.4) row.approved_quote_amount = 699.84;
        Object.assign(body.commercials, { exchange_rate: 1.35, subtotal: 699.84, tax_amount: 62.99, grand_total: 762.83 });
        return route.fallback({ postData: JSON.stringify(body) });
      });
      await open(flow, ownId);
      await flow.run.openPanel(flow.page, "customer");
      await flow.page.locator("#projectNumberEditor").fill("SQ-E2E-EARLIER");
      await flow.page.locator("#projectNumberEditor").press("Tab");
      await flow.page.locator("#sideNextButton").click();
      await flow.page.waitForFunction(() => state.activeSidePanel !== "customer" && !appIsBusy(), null, { timeout: 60000 });
      await flow.toDashboard();
      const { body } = await flow.run.api(flow.page, "GET", `/api/quote-sessions/${ownId}`);
      const { quoteDetails, quoteCommercialTouched, outputRows } = body.quote_session.draft_state;
      same([quoteDetails.currency, quoteDetails.exchange_rate, quoteCommercialTouched.quoteExchangeRate, outputRows[0].pricing_authority.variant, outputRows[0].approved_quote_amount],
        ["SGD", 1.35, true, "catalog", 699.84], "the quote is not saved as the earlier page saved it");
      await flow.openBrowser();
      const openSaves = await flow.savesOf(async () => {
        const words = await open(flow, ownId);
        assert(words.includes("This quote is in SGD, the currency of its pricing reference, so its exchange rate is 1. It was saved with 1.35.") && words.includes(NOW_8),
          "a quote saved at another rate in its reference's currency does not say so", words);
      });
      same(openSaves, [], "opening the quote saved it");
      await flow.run.openPanel(flow.page, "output");
      await flow.checkQuote({ ...finished, details: { ...DETAILS, projectNumber: "SQ-E2E-EARLIER" } });
    },
  },

  // A quote saved before half a cent rounded up: 40.5 at 2,946.45 is 119,331.225 and 8.7 at 40.25 is 350.175, and both were
  // saved a cent low. Opened today it keeps both amounts, also in its files, after Confirm on Quote Basis and in a duplicate.
  // A price typed today rounds up beside one that was saved, and so does the tax: 9% of 119,705.50 is 10,773.495.
  "half-cents": {
    seconds: 65,
    draft: cannedDraft([carpet(40.5), partition(8.7), sign(1)]),
    async steps(flow) {
      const rows = (carpetAmount) => [
        [FLOORS, "sqm synthetic carpet tile", "40.5 sqm", "2,946.45", carpetAmount],
        [STRUCTURES, "m length synthetic double side partition", "8.7 m length", "40.25", "350.17"],
        [STRUCTURES, "Wall sign with company name", "1 nos", "24.10", "24.10"],
        MANAGEMENT, WASTE,
      ];
      const saved = { rows: rows("119,331.22"), subtotal: "119,705.49", tax: "10,773.49", total: "130,478.98", details: DETAILS, pages: 2 };
      await flow.run.beforeExactCents(true, flow.page);
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await flow.decideLine("sign", "Include");
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      await flow.typePrice("sqm synthetic carpet tile", "2946.45");
      await flow.typePrice("Wall sign with company name", "24.1");
      await flow.checkOutput(saved);
      const id = await flow.quoteId();
      await flow.toDashboard();
      await flow.run.beforeExactCents(false);

      await flow.openBrowser();
      await flow.checkCard(id, saved);
      await flow.run.openDashboardQuote(flow.page, id);
      await flow.run.openPanel(flow.page, "output");
      await flow.checkQuote(saved);
      // Confirm again with nothing changed, and a duplicate: every saved amount stays.
      await flow.run.openPanel(flow.page, "basis");
      await flow.confirmPricing();
      await flow.checkQuote(saved);
      await flow.toDashboard();
      const copyId = await flow.duplicate(id);
      await flow.run.openDashboardQuote(flow.page, copyId);
      await flow.checkQuote(saved);
      await flow.typePrice("sqm synthetic carpet tile", "2946.46");
      await flow.typePrice("sqm synthetic carpet tile", "2946.45");
      await flow.checkQuote({ ...saved, rows: rows("119,331.23"), subtotal: "119,705.50", tax: "10,773.50", total: "130,479.00" });
      // Another line's quantity changed and confirmed: only that line is worked out anew.
      await flow.toDashboard();
      await flow.run.openDashboardQuote(flow.page, id);
      await flow.run.openPanel(flow.page, "basis");
      await flow.typeQuantity("partition", "9");
      await flow.confirmPricing();
      const changed = rows("119,331.22");
      changed[1] = [STRUCTURES, "m length synthetic double side partition", "9 m length", "40.25", "362.25"];
      await flow.checkQuote({ ...saved, rows: changed, subtotal: "119,717.57", tax: "10,774.58", total: "130,492.15" });
    },
  },

  // In a quote with an exchange rate an amount is its quantity times the unit price shown (#334). One saved while the whole
  // line was converted keeps its amounts: in the page left open over the update, opened afterwards, in its files, after Confirm
  // with nothing changed and in a duplicate. A line staff change takes the rule, and so do all lines once the rate changes,
  // also where the earlier way gives the changed line the amount it had.
  "converted-amounts": {
    seconds: 75,
    draft: cannedDraft([carpet(5), partition(8.7), chair(21)]),
    async steps(flow) {
      const changeRate = async (rate) => {
        await flow.run.openPanel(flow.page, "images");
        await typeRate(flow.page, rate);
        await flow.idle();
        await flow.run.openPanel(flow.page, "output");
      };
      const changeQuantity = async (lineId, quantity) => {
        await flow.run.openPanel(flow.page, "basis");
        await flow.typeQuantity(lineId, quantity);
        await flow.confirmPricing();
      };

      // Converted whole: 72.00 x 0.7391537 = 53.2191, 350.18 x 0.7391537 = 258.8368, 126.00 x 0.7391537 = 93.1334.
      await buildConvertedWhole(flow);
      await flow.checkOutput(usdQuote(["53.22", "258.84", "93.13"], ["405.19", "36.47", "441.66"], { chairCount: 21 }));

      // The update. The page left open works on as before, and the server takes what it saves: 132.00 x 0.7391537 = 97.5683.
      await flow.run.beforeConvertedLines(false);
      const saved = usdQuote(["53.22", "258.84", "97.57"], ["409.63", "36.87", "446.50"]);
      await changeQuantity("chair", "22");
      await flow.checkQuote(saved, ["xlsx"]);
      const id = await flow.quoteId();
      await flow.toDashboard();

      await flow.openBrowser();
      await flow.checkCard(id, saved);
      same(await flow.savesOf(async () => {
        await flow.run.openDashboardQuote(flow.page, id);
        await flow.run.openPanel(flow.page, "output");
      }), [], "opening the quote saved it");
      await flow.checkQuote(saved);
      await flow.run.openPanel(flow.page, "basis");
      await flow.confirmPricing();
      await flow.checkQuote(saved, ["xlsx"]);
      await flow.toDashboard();
      await flow.checkCard(id, saved);

      // In a duplicate too. 6 x 10.64 = 63.84, and back at 5 it is 53.20; the lines beside it stay.
      // Also when the page is loaded again before the copy has its prices.
      assert(await flow.duplicateRefreshed(id) !== id, "the copy did not open after the refresh");
      await flow.checkOutput(saved);
      await flow.toDashboard();
      const copyId = await flow.duplicate(id);
      await flow.checkOutput(saved);
      await flow.toDashboard();
      await flow.checkCard(copyId, saved);
      await flow.run.openDashboardQuote(flow.page, copyId);
      await flow.checkQuote(saved, ["xlsx"]);
      await changeQuantity("carpet", "6");
      await flow.checkOutput(usdQuote(["63.84", "258.84", "97.57"], ["420.25", "37.82", "458.07"], { sqm: 6 }));
      await changeQuantity("carpet", "5");
      await flow.checkQuote(usdQuote(["53.20", "258.84", "97.57"], ["409.61", "36.86", "446.47"]), ["xlsx"]);
      await flow.toDashboard();

      // Another rate: 6.00 x 0.7392 = 4.4352, so 22 x 4.44 = 97.68, though 132.00 x 0.7392 is the 97.57 it was; 8.7 x 29.75 =
      // 258.825. Back at the first rate every line follows the rule: 22 x 4.43 = 97.46.
      await flow.run.openDashboardQuote(flow.page, id);
      await changeRate("0.7392");
      await flow.checkOutput(usdQuote(["53.20", "258.83", "97.68"], ["409.71", "36.87", "446.58"], { prices: ["10.64", "29.75", "4.44"] }));
      await changeRate("0.7391537");
      const now = usdQuote(["53.20", "258.83", "97.46"], ["409.49", "36.85", "446.34"]);
      await flow.checkQuote(now);

      // 901 x 4.43 = 3,991.43 and 900 x 4.43 = 3,987.00, though 5,400.00 x 0.7391537 is 3,991.43 too.
      await changeQuantity("chair", "901");
      await flow.checkOutput(usdQuote(["53.20", "258.83", "3,991.43"], ["4,303.46", "387.31", "4,690.77"], { chairCount: 901 }));
      await changeQuantity("chair", "900");
      const fewer = usdQuote(["53.20", "258.83", "3,987.00"], ["4,299.03", "386.91", "4,685.94"], { chairCount: 900 });
      await flow.checkQuote(fewer);
      await flow.toDashboard();
      await flow.checkCard(id, fewer);
    },
  },

  // A copy of such a quote, changed in another tab before it has its prices, and its own page refreshed then: it has the amounts
  // of what it was changed to, not its source's (#445). At another rate 22 x 4.44 = 97.68, and in another currency at the same
  // rate 22 x 4.43 = 97.46. Of its own, because with these copies `converted-amounts` saves more than the app takes in a minute.
  "copy-changed-before-its-prices": {
    seconds: 60, // planned from a local run, before its first run on CI
    draft: cannedDraft([carpet(5), partition(8.7), chair(22)]),
    async steps(flow) {
      await buildConvertedWhole(flow);
      await flow.checkOutput(usdQuote(["53.22", "258.84", "97.57"], ["409.63", "36.87", "446.50"]));
      await flow.excel();
      const id = await flow.quoteId();
      await flow.toDashboard();
      await flow.run.beforeConvertedLines(false);
      await flow.openBrowser();
      const inAnotherTab = {
        rate: ["USD", "0.7392", usdQuote(["53.20", "258.83", "97.68"], ["409.71", "36.87", "446.58"], { prices: ["10.64", "29.75", "4.44"] })],
        currency: ["EUR", "0.7391537", { ...usdQuote(["53.20", "258.83", "97.46"], ["409.49", "36.85", "446.34"]), currency: "EUR" }],
      };
      for (const [what, [currency, rate, expected]] of Object.entries(inAnotherTab)) {
        let changedId = "";
        const openId = await flow.duplicateRefreshed(id, async (copyId) => {
          changedId = copyId;
          const tab = new QuoteFlow(flow.run, await flow.page.context().newPage());
          await tab.page.goto(flow.run.server.baseUrl + "/", { waitUntil: "domcontentloaded" });
          await tab.loaded();
          await flow.run.openDashboardQuote(tab.page, copyId);
          await flow.run.openPanel(tab.page, "images");
          await tab.page.locator("#quoteCurrency").selectOption(currency);
          await typeRate(tab.page, rate);
          await tab.toDashboard();
          await tab.page.close();
        });
        same(openId, changedId, `the copy whose ${what} was changed did not open after the refresh`);
        await flow.checkQuote(expected, ["xlsx"]);
        await flow.toDashboard();
      }
    },
  },

  // A quote from before PDFs had a page limit holds 97 pages (#384). Staff can still refresh, change the price, the logo
  // and the photos, make the Excel and duplicate it; only adding a PDF is refused. A logo, a photo and a duplicate send the
  // files again, the long PDF with them. A price alone need not: the server said at the refresh that it holds them all.
  "older-quote-over-the-page-limit": {
    seconds: 24,
    draft: cannedDraft([carpet(36), counter(2)]),
    async steps(flow) {
      const pdf = (name, pages) => ({ name, mimeType: "application/pdf", buffer: syntheticPdf(pages) });
      const saved = async (id) => {
        const { draft_files, draft_state } = (await (await flow.page.request.get(`${flow.run.server.baseUrl}/api/quote-sessions/${id}`)).json()).quote_session;
        return { files: draft_files.map((file) => file.name).sort(), price: draft_state.outputRows.find((row) => row.description.startsWith("Reception")).unit_price_override };
      };
      const expectSaved = async (label, saves, files, id, held) => {
        assert(saves.length && saves.every((save) => save.startsWith("200 ")) && (files === null || saves.includes(`200 with ${files} files`)), `${label}: not saved with its files`, saves);
        const now = await saved(id);
        assert(held(now), `${label}: the server does not hold the change`, now);
      };
      const refresh = async () => {
        await flow.page.reload();
        await flow.page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
        await flow.idle();
      };
      const addFile = (file) => flow.page.locator("#imageInput").setInputFiles(file);
      await flow.run.beforePdfPageLimit(true);
      await flow.page.evaluate(() => { PdfPageCount.of = async () => 0; });
      await flow.run.buildToBasis(flow.page, { references: [pdf("older.pdf", 97)] });
      await flow.decideLine("counter", "Include");
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      await flow.typePrice("Reception counter with timber top", "450");
      const id = await flow.quoteId();
      await flow.toDashboard();
      await flow.run.beforePdfPageLimit(false);

      await flow.openBrowser();
      await flow.run.openDashboardQuote(flow.page, id);
      await refresh();
      await flow.run.openPanel(flow.page, "output");
      await expectSaved("price after a refresh", await flow.savesOf(() => flow.typePrice("Reception counter with timber top", "452")), null, id,
        (now) => Number(now.price) === 452 && now.files.length === 3 && now.files.includes("older.pdf"));
      await flow.excel();

      await refresh();
      await flow.run.openPanel(flow.page, "customer");
      const logo = { name: "new-logo.png", mimeType: "image/png", buffer: await flow.run.png(flow.page, 200, 80) };
      await expectSaved("new logo", await flow.savesOf(() => flow.page.locator("#headerLogoInput").setInputFiles(logo)), 3, id, (now) => now.files.includes("new-logo.png"));

      await flow.run.openPanel(flow.page, "images");
      const photo = { name: "extra.png", mimeType: "image/png", buffer: await flow.run.png(flow.page, 300, 200) };
      await addFile(photo);
      await flow.page.waitForFunction(() => state.images.length === 3);
      await addFile(pdf("added.pdf", 1));
      await flow.page.locator("#imageUploadStatus").getByText("PDF references can have up to 96 pages in total across PDFs.", { exact: true }).waitFor({ state: "attached" });
      // Files are sent with the next change.
      await flow.run.openPanel(flow.page, "output");
      await expectSaved("added photo", await flow.savesOf(() => flow.typePrice("Reception counter with timber top", "453")), 4, id,
        (now) => now.files.includes("extra.png") && !now.files.includes("added.pdf"));

      await flow.toDashboard();
      let copyId;
      const saves = await flow.savesOf(async () => { copyId = await flow.duplicate(id); });
      await expectSaved("duplicate", saves, 4, copyId, (now) => now.files.includes("older.pdf") && now.files.length === 4);
    },
  },

  // Two photos of 10 MB, together more than a request other than a quote's own may hold (24 MB as sent), and a floor area in
  // Known details that differs from the AI's. Apply to all sizes the carpet and keeps a quantity already typed, and a refresh keeps it all.
  "large-photos-and-known-details": {
    seconds: 51,
    draft: cannedDraft([carpet(36), counter(2), spotlight(5)], { project: { booth_width: 6, booth_depth: 6,
      staff_booth_size: { booth_width: null, booth_depth: null, booth_area_sqm: 48, stated: "clear" } } }),
    async steps(flow) {
      const photos = [];
      for (const name of ["front.png", "side.png"]) photos.push({ name, mimeType: "image/png", buffer: await flow.run.png(flow.page, 3500, name === "front.png" ? 2900 : 2880) });
      await flow.run.buildToBasis(flow.page, { details: DETAILS, references: photos, knownDetails: "Booth is 48 sqm" });
      await flow.typeQuantity("spotlight", "7");
      await flow.page.locator('#basisReviewSurface [data-known-details-size="apply"]').click();
      await flow.idle();
      await flow.decideLine("counter", "Include");
      await flow.run.tickOpenLines(flow.page);
      await flow.refresh();
      await flow.idle();
      await flow.checkBasis({
        "Matched:synthetic-floors": { carpet: ["Include", "48 sqm"] },
        "Matched:synthetic-lighting-and-av": { spotlight: ["Include", "7 nos."] },
        "Unmatched:synthetic-structures": { counter: ["AI Proposal", "2 nos."] },
        ...SERVICES("Included"),
      }, "Quote Basis does not keep the applied size and the typed quantity");
      await flow.confirmPricing();
      await flow.checkQuote({
        rows: [
          [FLOORS, "sqm synthetic carpet tile", "48 sqm", "14.40", "691.20"],
          [STRUCTURES, "Reception counter with timber top", "2 nos", "-", "Price to be discussed"],
          [LIGHTING, "nos. synthetic spotlight 6 inch", "7 nos", "14.30", "100.10"],
          MANAGEMENT, WASTE,
        ],
        subtotal: "791.30", tax: "71.22", total: "862.52", later: 1, details: DETAILS, pages: 2,
      });
      same((await flow.savedFiles()).filter(([name]) => photos.some((photo) => photo.name === name)), photos.map(({ name, buffer }) => [name, ...fingerprint(buffer)]), "the saved quote does not hold the photos as they were sent");
    },
  },

  // A logo almost as large as the app takes, printed by the Standard template. An admin then makes another template the
  // default, with a smaller logo; the quote reopened elsewhere prints the same logo and figures by it.
  "large-logo-and-changed-template": {
    seconds: 30,
    draft: cannedDraft([carpet(36), counter(2)]),
    async steps(flow) {
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await flow.decideLine("counter", "Include");
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      await flow.run.openPanel(flow.page, "quote_company");
      await flow.page.locator("#headerLogoInput").setInputFiles({ name: "large-logo.png", mimeType: "image/png", buffer: await flow.run.logoPicture(flow.page, 2100, 840) });
      await flow.idle();
      await flow.run.openPanel(flow.page, "output");
      const quote = {
        rows: [
          [FLOORS, "sqm synthetic carpet tile", "36 sqm", "14.40", "518.40"],
          [STRUCTURES, "Reception counter with timber top", "2 nos", "-", "Price to be discussed"],
          MANAGEMENT, WASTE,
        ],
        subtotal: "518.40", tax: "46.66", total: "565.06", later: 1, details: DETAILS, pages: 2,
      };
      await flow.checkQuote(quote);
      const id = await flow.quoteId();
      const standard = JSON.parse(await fs.readFile(new URL("../templates/quote-template/standard.json", import.meta.url), "utf8"));
      const blocks = standard.blocks.map((block) => block.type === "logo"
        ? { ...block, logo: { ...block.logo, width_mm: 30, height_mm: 12 } } : block);
      await flow.useTemplate({ ...standard, name: "Synthetic Smaller Logo", blocks });
      // 30 by 12 mm, in points.
      await (await flow.secondBrowser(id)).checkQuote({ ...quote, logo: { column: 9, row: 2, box: [85, 34] } });
    },
  },

  // A company profile with a logo of 1 MB: saved, loaded and used on a quote, then saved again under its name in other
  // letters. Another browser gives that profile another logo and other details; the first quote, opened again in either
  // browser, keeps its own, and so do the Excel and the PDF made then (#197).
  "company-profile-saved-again": {
    seconds: 32, // 23 in its first CI run, with room for a slow one
    draft: cannedDraft([carpet(36), spotlight(5)]),
    async steps(flow) {
      const { page, run } = flow;
      const later = "synthetic big logo";
      let company = null;
      await run.buildToBasis(page, { details: DETAILS, atCompany: async () => {
        const big = await run.logoPicture(page, 1000, 840);
        assert(big.length > 950000 && big.length < 1050000, "the logo is not of about 1 MB", big.length);
        await page.locator("#headerLogoInput").setInputFiles({ name: "big-logo.png", mimeType: "image/png", buffer: big });
        await page.waitForFunction(() => state.headerLogo?.name === "big-logo.png", null, { timeout: 30000 });
        company = await flow.company();
        same(company.logo, run.logo.sha256, "Quote Company does not show the 1 MB logo");
        await flow.saveProfile("Synthetic Big Logo");
        await page.locator("#headerDetailsEditor").fill("Synthetic other header");
        await page.locator("#headerLogoInput").setInputFiles({ name: "other-logo.png", mimeType: "image/png", buffer: await run.png(page, 120, 60) });
        await page.waitForFunction(() => state.headerLogo?.name === "other-logo.png", null, { timeout: 30000 });
        await flow.loadProfile("Synthetic Big Logo");
        same(await flow.company(), company, "the loaded profile does not hold the logo and the details it was saved with");
      } });
      await run.tickOpenLines(page);
      await flow.confirmPricing();
      const quote = {
        rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", "14.40", "518.40"], [LIGHTING, "nos. synthetic spotlight 6 inch", "5 nos", "14.30", "71.50"], MANAGEMENT, WASTE],
        subtotal: "589.90", tax: "53.09", total: "642.99", details: DETAILS, pages: 2,
      };
      await flow.checkQuote(quote);
      const id = await flow.quoteId();
      // The same name in other letters renames the profile; the open quote stays as it is.
      await run.openPanel(page, "quote_company");
      const others = (await flow.savedProfiles()).filter((name) => name !== "Synthetic Big Logo");
      await flow.saveProfile(later, { overwrites: true });
      same((await flow.savedProfiles()).sort(), [...others, later].sort(), "Current Profile does not list the profile once, under its new letters");
      await run.openPanel(page, "output");
      await flow.checkOutput(quote);
      // Another browser saves other details and another logo over it, from a quote of its own that never reaches Output.
      const logo = run.logo;
      const other = new QuoteFlow(run, await run.signedInPage({ address: "203.0.113.3" }));
      await run.buildToBasis(other.page, { details: { customer: "Another Synthetic Customer" }, atCompany: async () => {
        await other.loadProfile(later);
        await other.page.locator("#headerLogoInput").setInputFiles({ name: "second-logo.png", mimeType: "image/png", buffer: await run.png(other.page, 200, 80) });
        await other.page.waitForFunction(() => state.headerLogo?.name === "second-logo.png", null, { timeout: 30000 });
        await other.page.locator("#headerDetailsEditor").fill("Synthetic second header");
        await other.page.locator("#quoteCompanyNameEditor").fill("Synthetic Second Company");
        await other.saveProfile(later, { overwrites: true });
      } });
      await run.tickOpenLines(other.page);
      await run.confirm(other.page, { goOn: false });
      await run.finishDetails(other.page, { toOutput: false });
      const changed = await run.api(other.page, "GET", "/api/settings/profiles");
      assert(changed.body.company_profiles.find((profile) => profile.label === later)?.defaults?.company?.header_details === "Synthetic second header",
        "the other browser's profile was not saved");
      await other.page.context().close();
      run.logo = logo;
      // The first quote in both browsers: its own company and logo, and both files made again from them.
      await page.locator("#backToDashboardButton").click();
      await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
      await flow.refresh();
      await run.openDashboardQuote(page, id);
      // The second opens it once the first has its files: making them saves the quote, and a browser behind that gets none.
      for (const open of [async () => flow, () => flow.secondBrowser(id)]) {
        const reopened = await open();
        await run.openPanel(reopened.page, "quote_company");
        same(await reopened.company(), company, "the reopened quote does not keep the company and logo it was made with");
        await run.openPanel(reopened.page, "output");
        await reopened.checkQuote(quote);
      }
    },
  },

  // One quote open in two browsers. The first changes a price; the second, still showing the old price, gets neither file,
  // and once it reopens the quote it shows the new price and both files hold it.
  "two-browsers-on-one-quote": {
    seconds: 18,
    draft: cannedDraft([carpet(36), spotlight(5)]),
    async steps(flow) {
      await flow.run.buildToBasis(flow.page, { details: DETAILS });
      await flow.run.tickOpenLines(flow.page);
      await flow.confirmPricing();
      const quote = (...carpetPrice) => ({ rows: [[FLOORS, "sqm synthetic carpet tile", "36 sqm", ...carpetPrice], [LIGHTING, "nos. synthetic spotlight 6 inch", "5 nos", "14.30", "71.50"], MANAGEMENT, WASTE],
        details: DETAILS, pages: 2 });
      const before = { ...quote("14.40", "518.40"), subtotal: "589.90", tax: "53.09", total: "642.99" };
      const after = { ...quote("20.00", "720.00"), subtotal: "791.50", tax: "71.24", total: "862.74" };
      const second = await flow.secondBrowser(await flow.quoteId());
      await second.checkOutput(before);
      await flow.typePrice("sqm synthetic carpet tile", "20");
      await second.fileRefused("#sideDownloadButton");
      await second.page.locator("#excelGeneratingCloseButton").click();
      await second.fileRefused("#sideViewPdfButton");
      await second.page.locator("#reopenQuoteButton").click();
      await second.page.waitForFunction(() => !state.isBooting && !state.quoteSessionRestoreBusy && document.querySelector("#excelGeneratingModal").hidden, null, { timeout: 60000 });
      await second.idle();
      await second.run.openPanel(second.page, "output");
      await second.checkQuote(after);
    },
  },

  // A refresh while Re-Analyse runs, then the session ends. Signed in again, staff get its answer on the same quote, with
  // their typed price kept and the AI asked once, and the quote is whole after a logout too, also one pressed while Re-Analyse
  // runs. It has no payment terms and no notes: neither file prints a number for them.
  "interrupted-analysis-and-sign-in": {
    seconds: 32,
    draft: cannedDraft([carpet(36), counter(2)]),
    async steps(flow) {
      const { page, run } = flow;
      const details = { ...DETAILS, terms: [], notes: [] };
      const cases = new AnalysisCases(run);
      await run.buildToBasis(page, { details });
      await flow.decideLine("counter", "Include");
      await run.tickOpenLines(page);
      await flow.confirmPricing();
      await flow.typePrice("Reception counter with timber top", "450");
      const id = await flow.quoteId();
      const running = () => page.waitForFunction(() => state.isAnalysisRunning && state.activeJob?.phase === "running", null, { timeout: 30000 });
      const finish = await cases.holdStatus(page);
      await run.setScenario(cannedDraft([carpet(42), counter(2)]));
      await run.openPanel(page, "basis");
      await cases.reAnalyse(page);
      await running();
      await flow.refresh();
      await running();
      await page.context().clearCookies();
      await page.waitForURL((url) => url.pathname === "/login", { timeout: 30000 });
      await flow.signInAgain();
      await running();
      finish();
      await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
      await run.basisReady(page);
      await flow.idle();
      same([await flow.quoteId(), await cases.aiCalls()], [id, 2], "the interrupted analysis did not come back to its quote from one AI call");
      await flow.checkBasis({
        "Matched:synthetic-floors": { carpet: ["Confirm", "42 sqm"] },
        "Matched:synthetic-structures": { counter: ["AI Confirm", "2 nos."] },
        ...SERVICES("Confirm"),
      }, "Quote Basis does not hold the interrupted analysis");
      await flow.decideLine("counter", "Include");
      await run.tickOpenLines(page);
      await flow.confirmPricing();
      const quote = {
        rows: [
          [FLOORS, "sqm synthetic carpet tile", "42 sqm", "14.40", "604.80"],
          [STRUCTURES, "Reception counter with timber top", "2 nos", "450.00", "900.00"],
          MANAGEMENT, WASTE,
        ],
        subtotal: "1,504.80", tax: "135.43", total: "1,640.23", details, pages: 2,
      };
      await flow.checkQuote(quote);
      await page.locator("#topbarLogoutLink").click();
      await page.waitForURL((url) => url.pathname === "/signed-out", { timeout: 30000 });
      await flow.signInAgain();
      await run.openDashboardQuote(page, id);
      await flow.checkOutput(quote);

      // Logout asks before that analysis' answer is lost; the quote and its files stay as they were.
      await run.setScenario(cannedDraft([carpet(50), counter(3)]));
      await run.openPanel(page, "basis");
      const finishLast = await cases.holdStatus(page);
      await cases.reAnalyse(page);
      await running();
      await page.locator("#topbarLogoutLink").click();
      await page.locator("#confirmResetDraftButton", { hasText: "Log out anyway" }).click();
      await page.waitForURL((url) => url.pathname === "/signed-out", { timeout: 30000 });
      finishLast();
      await flow.signInAgain();
      await run.openDashboardQuote(page, id);
      await run.openPanel(page, "output");
      await flow.checkQuote(quote);
    },
  },
};

// The suites leg 1's CI job also runs, by package script, each with its slowest time over 24 green CI runs of 23 and 24 Dec 2026;
// the templates are planned above theirs (76 s) for the step that moves and prints a template (#390).
const otherSuites = { "playwright:alpha-smoke": 21, "playwright:quote-templates": 95 };
// parseArgs refuses any argument it does not know.
const { values: args } = parseArgs({ options: { only: { type: "string" }, shard: { type: "string" }, of: { type: "string" }, list: { type: "boolean" } } });
let chosen = { scenarios: Object.keys(scenarios) };
if (args.only !== undefined) {
  assert(args.shard === undefined && args.of === undefined, "--only runs one scenario; it does not go with --shard and --of");
  assert(Object.hasOwn(scenarios, args.only), "unknown scenario", { only: args.only, scenarios: chosen.scenarios });
  chosen = { scenarios: [args.only] };
} else if (args.shard !== undefined || args.of !== undefined) {
  const [shard, of] = [args.shard, args.of].map((value) => (/^[1-9]\d?$/.test(value ?? "") ? Number(value) : 0));
  assert(shard && of && shard <= of, "--shard <n> --of <legs> needs a leg from 1 to the number of legs", { shard: args.shard, of: args.of });
  const otherSeconds = Object.values(otherSuites).reduce((sum, seconds) => sum + seconds, 0);
  chosen = planLegs(Object.fromEntries(Object.entries(scenarios).map(([name, { seconds }]) => [name, seconds])), of, otherSeconds)[shard - 1];
  if (shard === 1) chosen.otherSuites = otherSuites;
}
if (args.list) {
  await new Promise((written) => process.stdout.write(JSON.stringify(chosen) + "\n", written));
  process.exit(0);
}
const database = Boolean(process.env.SQAG_TEST_POSTGRES_HOST);
assert(database || process.env.CI !== "true", "CI must run the quote flow in database mode: SQAG_TEST_POSTGRES_HOST is not set");
const storage = database ? "database" : "sqlite";
if (!database) console.log("NOTE: no SQAG_TEST_POSTGRES_HOST, so a SQLite database stands in for live's PostgreSQL and object storage.");

// Each scenario has its own server, database and browser, and one that fails never hides the others.
for (const [name, { draft, catalogueItems, steps }] of Object.entries(scenarios).filter(([name]) => chosen.scenarios.includes(name))) {
  const run = new SyntheticQuoteRun("e2e-" + name);
  const started = Date.now();
  let flow = null;
  try {
    await run.start(draft, { storage, catalogueItems });
    await run.seedDatabase();
    flow = new QuoteFlow(run, await run.signedInPage());
    await steps(flow);
    // On a fast computer a whole scenario can fall in one minute: too many saves fail here, whether or not the app refused one.
    assert(!run.saves.tooMany(), "too many saves");
    // saves: the most one browser sent to one address.
    run.finish({ scenario: name, storage, saves: run.saves.most(), seconds: Math.round((Date.now() - started) / 1000) });
  } catch (error) {
    console.error("FAIL " + name);
    if (run.saves.tooMany()) console.error(run.saves.tooMany());
    run.fail(error);
    await flow?.page.screenshot({ path: run.runRoot + "/failure.png" }).catch(() => {});
  } finally {
    await run.close();
  }
}
