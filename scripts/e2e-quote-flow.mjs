// Whole quotes in the real app, as staff make them (#390): upload, a canned AI reply, Quote Basis review, Confirm
// pricing, Output, Excel, PDF and the Dashboard. Every scenario compares quantities, prices, amounts and totals written
// here by hand with the screen and with the rows read back from the Excel and PDF files themselves.
//
// Storage is live's own (database quotes on the disposable PostgreSQL service, object files) when
// SQAG_TEST_POSTGRES_HOST is set, and CI requires it; elsewhere a SQLite database stands in and the result says so.
// The PDF needs LibreOffice or Excel, as the app does. Synthetic data, loopback only, no paid AI.
//
// usage: node scripts/e2e-quote-flow.mjs [--only <scenario>]
import { SyntheticQuoteRun, assert, syntheticPdf } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow, cannedDraft } from "./lib/quote-flow-steps.mjs";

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

const scenarios = {
  // One quote from upload to the Dashboard: each group's blocks, their tick and X, the booth box and the quantity boxes.
  "full-flow": {
    draft: cannedDraft([carpet(36), vinyl(8), counter(2), chair(4), table(2), banner(6), spotlight(5)], { profile: "6m x 6m booth footprint, corner" }),
    async steps(flow) {
      const { page } = flow;
      await flow.checkCounts([0, 0, 0], "a new workspace's Dashboard is not empty");
      await flow.run.buildToBasis(page);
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
        subtotal: "896.10", tax: "80.65", total: "976.75", later: 1,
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
    draft: cannedDraft([carpet(36), vinyl(8), counter(2), flagpole(1), sign(1), door(1), banner(3.33), spotlight(5), chair(4)]),
    async steps(flow) {
      await flow.run.buildToBasis(flow.page);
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
        // Only a line with nothing near it in the reference can be priced later; the others wait for a typed price.
        "Review:synthetic-structures": { sign: ["AI Proposal", "1 nos."], door: ["Exclude", "1 nos."] },
        "Unmatched:synthetic-structures": { counter: ["AI Proposal", "2 nos."], flagpole: ["AI Proposal", "1 nos."] },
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
      await flow.checkQuote({ rows: rows(["-", "Price to be discussed"]), subtotal: "740.96", tax: "66.69", total: "807.65", later: 2 });
      await flow.typePrice("Outdoor flagpole with base", "1234.56");
      const priced = { rows: rows(["1,234.56", "1,234.56"]), subtotal: "1,975.52", tax: "177.80", total: "2,153.32", later: 1 };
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
    draft: cannedDraft([carpet(36), vinyl(8), counter(2), door(1), banner(6)]),
    async steps(flow) {
      await flow.run.buildToBasis(flow.page);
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
        subtotal: "2,328.10", tax: "209.53", total: "2,537.63",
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
      await flow.checkQuote({ rows: rows(["500.00", "1,000.00"]), subtotal: "2,127.60", tax: "191.48", total: "2,319.08" });
    },
  },

  // A copy has its own files with its source's prices. An admin then changes a price in the pricing reference: the
  // finished quote keeps the prices it was sent with, and a new quote in a newly opened browser takes the new price.
  // Not checked, because today neither works: a copy made after the change, and a new quote in a browser left open.
  "duplicate-and-changed-reference": {
    draft: cannedDraft([carpet(36), counter(2), banner(6), spotlight(5)]),
    async steps(flow) {
      const build = async () => {
        await flow.run.buildToBasis(flow.page);
        await flow.decideLine("counter", "Include");
        await flow.run.tickOpenLines(flow.page);
        await flow.confirmPricing();
        await flow.typePrice("Reception counter with timber top", "450");
      };
      const rows = (...carpetPrice) => [
        [FLOORS, "sqm synthetic carpet tile", "36 sqm", ...carpetPrice],
        [STRUCTURES, "Reception counter with timber top", "2 nos", "450.00", "900.00"],
        [GRAPHICS, "sqm synthetic hanging banner", "6 sqm", "21.60", "129.60"],
        [LIGHTING, "nos. synthetic spotlight 6 inch", "5 nos", "14.30", "71.50"],
        MANAGEMENT, WASTE,
      ];
      const before = { rows: rows("14.40", "518.40"), subtotal: "1,619.50", tax: "145.76", total: "1,765.26" };
      const after = { rows: rows("18.00", "648.00"), subtotal: "1,749.10", tax: "157.42", total: "1,906.52" };
      await build();
      await flow.checkQuote(before);
      const sourceId = await flow.quoteId();
      await flow.toDashboard();
      const copyId = await flow.duplicate(sourceId);
      await flow.checkCounts([2, 1, 1], "the copy has files before it is generated");
      await flow.run.openDashboardQuote(flow.page, copyId);
      await flow.checkQuote(before);
      await flow.toDashboard();
      await flow.checkCounts([2, 2, 2], "the Dashboard does not count the copy's own files");

      await flow.changeReferenceCost("sqm synthetic carpet tile", "15");
      await flow.run.openDashboardQuote(flow.page, sourceId);
      await flow.checkOutput(before);
      await flow.toDashboard();
      await flow.checkCard(sourceId, before);
      await flow.openBrowser();
      await build();
      await flow.checkQuote(after);
    },
  },

  // A quote from before PDFs had a page limit holds 97 pages (#384). Staff can still refresh, change the price, the logo
  // and the photos, make the Excel and duplicate it; only adding a PDF is refused. A logo, a photo and a duplicate send the
  // files again, the long PDF with them. A price alone need not: the server said at the refresh that it holds them all.
  "older-quote-over-the-page-limit": {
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
};

const only = process.argv.indexOf("--only") > 0 ? process.argv[process.argv.indexOf("--only") + 1] : "";
assert(!only || scenarios[only], "unknown scenario", { only, scenarios: Object.keys(scenarios) });
const database = Boolean(process.env.SQAG_TEST_POSTGRES_HOST);
assert(database || process.env.CI !== "true", "CI must run the quote flow in database mode: SQAG_TEST_POSTGRES_HOST is not set");
const storage = database ? "database" : "sqlite";
if (!database) console.log("NOTE: no SQAG_TEST_POSTGRES_HOST, so a SQLite database stands in for live's PostgreSQL and object storage.");

// Each scenario has its own server, database and browser, and one that fails never hides the others.
for (const [name, { draft, steps }] of Object.entries(scenarios).filter(([name]) => !only || name === only)) {
  const run = new SyntheticQuoteRun("e2e-" + name);
  const started = Date.now();
  let flow = null;
  try {
    await run.start(draft, { storage });
    await run.seedDatabase();
    flow = new QuoteFlow(run, await run.signedInPage());
    await steps(flow);
    run.finish({ scenario: name, storage, seconds: Math.round((Date.now() - started) / 1000) });
  } catch (error) {
    console.error("FAIL " + name);
    run.fail(error);
    await flow?.page.screenshot({ path: run.runRoot + "/failure.png" }).catch(() => {});
  } finally {
    await run.close();
  }
}
