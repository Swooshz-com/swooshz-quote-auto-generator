// What staff ask in Re is what Output, the Excel and the PDF print, at the price of the listed item its words name (#430
// rows 6 and 7), and words typed into a row of Output that are another listed item ask before the row becomes it
// (INT-SQAG-202612310004). Synthetic data, mocked AI reply, no paid AI.
// Run one part: node scripts/playwright-re-prints.mjs printed|asked|currency|promised.
import { SyntheticQuoteRun, assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const part = ["printed", "asked", "currency", "promised"].find((name) => name === process.argv[2]);
assert(part, "say which part to run: printed, asked, currency or promised");
const run = new SyntheticQuoteRun("re-prints-" + part);
const staff = new OutputStaff(run);
const item = (id, description, price, unit = "sqm") => ({ section: "Synthetic Platforms", id, description, unit_hint: unit, sale_unit_price: price,
  internal_cost: price / 1.2, default_quantity: 1, default_quote_amount: price, gst_multiplier: 1, markup_multiplier: 1.2,
  remarks: [], extra_values: [], aliases: [], match_terms: [], object_families: [], visual_references: [] });
const ALU = "100mm raised platform with aluminum edging", WOOD = "100mm raised platform with wooden edging", HIGH = "200mm raised platform with aluminum edging";
const catalogueItems = [item("plat-alu", "sqm " + ALU, 40), item("plat-wood", "sqm " + WOOD, 45), item("plat-alu-200", "sqm " + HIGH, 55), item("lift", "Forklift", 80, "hour")];
const line = (id, section, text, quantity, unit, keyword) => ({ id, section, text, quantity, unit, keyword });
const LINES = {
  detail: line("detail", "Synthetic Platforms", "sqm " + ALU, 36, "sqm", "plat-alu"),
  "other-item": line("other-item", "Synthetic Platforms", "sqm " + HIGH, 20, "sqm", "plat-alu-200"),
  "typed-other-item": line("typed-other-item", "Synthetic Platforms", "sqm " + ALU, 10, "sqm", "plat-alu"),
  "words-typed": line("words-typed", "Synthetic Platforms", "sqm " + ALU, 7, "sqm", "plat-alu"),
  "ticked-back": line("ticked-back", "Synthetic Platforms", "sqm " + ALU, 5, "sqm", "plat-alu"),
  "no-item": line("no-item", "Synthetic Floors", "sqm synthetic vinyl floor finish", 8, "sqm", "synthetic-floors-synthetic-vinyl-floor-finish"),
  own: line("own", "Synthetic Structures", "Reception counter with timber top", 2, "nos"),
  typed: line("typed", "Synthetic Floors", "sqm synthetic carpet tile", 36, "sqm", "synthetic-floors-synthetic-carpet-tile"),
  "typed-own": line("typed-own", "Synthetic Structures", "Storage room door with lock", 1, "nos"),
  included: line("included", "Synthetic Rentals", "nos. synthetic cafe chair", 4, "nos", "synthetic-rentals-synthetic-cafe-chair"),
};
const listed = (price, name) => `Price: ${price} SGD per sqm, from "sqm ${name}".`;
// What staff ask for each line, the line the AI gives back, and what the preview says of its price.
const ASKED = {
  detail: ["say it covers the full floor beneath the carpet", ALU + ", full floor coverage beneath carpet", listed("40.00", ALU)],
  "other-item": ["make it the 100mm one with wooden edging, over the full floor", WOOD + ", full floor coverage beneath carpet", listed("45.00", WOOD)],
  "typed-other-item": ["wooden edging please", WOOD, "It keeps its typed price, 33.00 SGD per sqm."],
  "words-typed": ["add for the store", ALU + ", for the store", listed("40.00", ALU)],
  "ticked-back": ["wooden edging, for the stage", WOOD + ", for the stage", listed("45.00", WOOD)],
  "no-item": ["make it a 150mm raised platform with wooden edging", "150mm raised platform with wooden edging", "This is no longer the same catalogue item, so its catalogue price "
    + "will not be kept. Apply it, then pick a possible match on the line or type its price in Output."],
  own: ["marble top", "Reception counter with marble top", ""],
  typed: ["in dark grey", "synthetic carpet tile, dark grey", "It keeps its typed price, 12.50 SGD per sqm."],
  "typed-own": ["glass door", "Storage room glass door with lock", "It keeps its typed price, 70.00 SGD per nos."],
  included: ["white, for the lounge", "synthetic cafe chair, white, for the lounge", "It stays Included."],
};
// Output after Confirm: the words of each line, its unit price and its amount. The price of `own` is typed then.
const PRINTED = {
  detail: [ASKED.detail[1], "40.00", "1,440.00"],
  "other-item": [ASKED["other-item"][1], "45.00", "900.00"],
  "typed-other-item": ["sqm " + WOOD, "33.00", "330.00"], // the item's own name, as its list has it
  "words-typed": [ASKED["words-typed"][1], "40.00", "280.00"],
  "ticked-back": [ASKED["ticked-back"][1], "45.00", "225.00"],
  "no-item": [ASKED["no-item"][1], "45.00", "360.00"],
  own: [ASKED.own[1], "99.00", "198.00"],
  typed: [ASKED.typed[1], "12.50", "450.00"],
  "typed-own": [ASKED["typed-own"][1], "70.00", "70.00"],
  included: [ASKED.included[1], "Included", "Included"],
};

const shown = (page) => page.evaluate((ids) => Object.fromEntries(ids.map((id) => state.outputRows.find((row) => row.source_basis_line_id === id)).filter(Boolean)
  .map((row) => [row.source_basis_line_id, [row.description, outputCellDisplayValue(row, "quoted_unit_price"), outputCellDisplayValue(row, "amount")]])), Object.keys(LINES));
const included = async (page, id) => {
  const index = await staff.outputIndex(page, id);
  await page.locator(`#pricingMatchesBody tr[data-output-row="${index}"] [data-output-price-entry="quote"]`).click();
  await page.locator('[data-output-included-action="true"]').first().click();
  await staff.idle(page);
};
// Re on a line, up to Apply: the preview shows the line asked for. Returns what it says of the price.
const said = async (flow, id, message, text, size = {}) => {
  await flow.askAbout(id, message, { tag: null, quantity: null, unit: null, text, ...size });
  const proposed = (await flow.page.locator("#basisChatProposal").innerText()).replace(/\s+/g, " ").split("PROPOSED ").at(-1);
  assert(proposed.includes(text), "the preview does not show the line staff asked for: " + id, proposed);
  await flow.page.locator("#basisChatApplyButton").click();
  await flow.page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
  return (proposed.match(/(Price: |It keeps |It stays |The row keeps |This is no longer ).*?(?= AFFECTED)/) || [""])[0];
};
const start = async (ids, atUpload = async () => {}, loadCompany = true) => {
  await run.start(cannedDraft(ids.map((id) => LINES[id])), { catalogueItems });
  const page = await run.signedInPage(), flow = new QuoteFlow(run, page);
  await run.buildToBasis(page, { atUpload: () => atUpload(page), loadCompany });
  await staff.decideAll(page);
  return { page, flow };
};

const parts = {
  async printed() {
    const { page, flow } = await start(Object.keys(LINES));
    await flow.confirmPricing();
    for (const [id, price] of [["typed-other-item", "33"], ["typed", "12.5"], ["typed-own", "70"]]) await staff.typeInOutput(page, id, "unit_price_override", price, { saved: false });
    await staff.typeInOutput(page, "words-typed", "description", "Platform as agreed");
    await included(page, "included");
    await run.openPanel(page, "basis");
    const xAndTick = async (ids) => {
      for (const id of ids) await run.tag(page, id, "Exclude");
      await flow.idle();
      for (const id of ids) await run.tag(page, id, "Include");
      await flow.idle();
    };
    await xAndTick(["ticked-back"]);

    for (const [id, [message, text, price]] of Object.entries(ASKED)) same(await said(flow, id, message, text), price, "what the preview says of the price of " + id);
    await flow.idle();
    const offers = await page.evaluate(() => Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines || []).filter((entry) => entry.possible_pricing_matches?.length)
      .map((entry) => [entry.id, entry.possible_pricing_matches.map((match) => match.pricing_keyword)])));
    same(offers, { "no-item": ["plat-wood"] }, "the possible matches after Re");
    await page.locator('#basisReviewSurface li[data-basis-key="no-item"] .basis-line-possible-match', { hasText: "wooden edging" }).first().click();
    await flow.confirmPricing();
    same(await shown(page), { ...PRINTED, own: [ASKED.own[1], "???", "???"] }, "Output after Re");
    await staff.typeInOutput(page, "own", "unit_price_override", "99");
    const printed = async (on, when) => {
      same(await shown(on.page), PRINTED, "Output " + when);
      await on.checkExcelIsOutput(await on.excel());
    };
    await printed(flow, "after Re");
    const words = (await flow.readFile("pdf", await flow.pdf())).rows.map((row) => [row.description].flat().join(" ").replace(/\s+/g, " "));
    for (const [text] of Object.values(PRINTED)) assert(words.includes(text), "the PDF does not print the line", { text, words });

    // The Reference price column has the price of each row's item, and Use reference price gives it back on a changed line.
    const reference = (ids) => page.evaluate((wanted) => wanted.map((id) => outputCatalogueBaseline(state.outputRows.find((row) => row.source_basis_line_id === id))), ids);
    same(await reference(["detail", "other-item", "typed", "no-item", "own"]), [40, 45, 14.4, 45, null], "the reference prices of changed lines");

    // X and tick, then another Confirm: no old price is missed and nothing changes (row 7).
    await run.openPanel(page, "basis");
    await xAndTick(["detail", "other-item", "no-item", "words-typed"]);
    await flow.confirmPricing();
    await printed(flow, "after X, tick and another Confirm");

    const id = await flow.quoteId();
    const other = new QuoteFlow(run, await run.signedInPage({ address: "203.0.113.21" }));
    await run.openDashboardQuote(other.page, id);
    await run.openPanel(other.page, "output");
    await printed(other, "in another browser");
    await other.toDashboard();
    await duplicateQuote(other.page, id);
    await run.openPanel(other.page, "basis");
    await other.confirmPricing();
    await printed(other, "of a copy");
  },

  // Words typed into a row of Output that are another listed item: the page asks, and only a yes changes the row.
  async asked() {
    const { page, flow } = await start(["detail", "typed-other-item", "typed", "typed-own"]);
    await flow.confirmPricing();
    await staff.typeInOutput(page, "typed-other-item", "unit_price_override", "33", { saved: false });
    await staff.typeInOutput(page, "typed-own", "unit_price_override", "70");
    const expected = await shown(page);
    let question = page.locator("#resetDraftConfirmModal");
    // The server's answer on the words typed, which comes before the page can ask.
    const typeWords = async (id, words) => {
      const answer = flow.page.waitForResponse((response) => new URL(response.url()).pathname === "/api/line-items/listed-item");
      await staff.typeInOutput(flow.page, id, "description", words, { saved: false });
      assert((await answer).status() === 200, "the server did not read the words", (await answer).status());
    };
    const asks = async (name, price, detail) => {
      await question.waitFor({ state: "visible", timeout: 15000 });
      same((await question.innerText()).replace(/\s+/g, " ").trim(), `OUTPUT Change this row to the listed item? The new words match "${name}", ${price}. ${detail} No, keep it Yes, change it`, "the question");
    };
    const answer = async (button) => {
      await flow.page.locator(button).click();
      await question.waitFor({ state: "hidden", timeout: 5000 });
      await flow.idle();
    };
    const [YES, NO] = ["#confirmResetDraftButton", "#cancelResetDraftButton"];
    const OVER_TYPED = "Yes gives the row that price in place of SGD 33.00. No keeps SGD 33.00 with the new words.";
    const lineOf = (id) => page.evaluate((wanted) => {
      const line = state.quoteBasisSections.flatMap((section) => section.lines || []).find((entry) => entry.id === wanted);
      return [line.pricing_keyword || "", line.text, line.own_words === true];
    }, id);
    const check = async (when) => same(await shown(page), expected, "Output " + when);

    // No: the typed price stays with the new words, and the line is the item it was.
    await typeWords("typed-other-item", WOOD + ", by the door");
    await asks("sqm " + WOOD, "45.00 SGD per sqm", OVER_TYPED);
    expected["typed-other-item"] = [WOOD + ", by the door", "33.00", "330.00"];
    await check("while the question is open");
    await answer(NO);
    await check("after a no");
    same((await lineOf("typed-other-item"))[0], "plat-alu", "a no changed the item of the line");
    await typeWords("typed-other-item", WOOD + ", by the front door");
    await flow.idle();
    assert(await question.isHidden(), "the page asks again about an item staff said no to");

    // The server gives no price: the row stays as it was before the yes, and staff read why.
    const NOT_GIVEN = "Reference price could not be confirmed.";
    const saysWhy = async (on, why, told, [name, price], detail) => {
      await asks("sqm " + name, price, detail);
      await on.page.route("**/api/quote-sessions/pricing-selections", told, { times: 1 });
      await answer(YES);
      same((await on.page.locator("#pricingReviewMessages").innerText()).replace(/\s+/g, " ").trim(), why, "what staff read when the price was not given");
    };
    const json = (status, body) => (route) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    const noPrice = {
      [`${NOT_GIVEN} Too many requests in a short time. Wait a minute, then try again. Code: RATE_LIMITED.`]:
        json(429, { status: "rate_limited", error_code: "RATE_LIMITED", errors: ["Too many requests."] }),
      [`${NOT_GIVEN} The connection was interrupted. Check your internet connection, then try again. Code: CONNECTION_LOST.`]: (route) => route.abort("failed"),
      [`${NOT_GIVEN} Review this row before exporting. Code: INTERNAL_ERROR.`]:
        json(500, { status: "error", error_code: "INTERNAL_ERROR", error_reference: "ERR-0123abcd", errors: ["Failed."] }),
    };
    const items = [[HIGH, "55.00 SGD per sqm"], [WOOD, "45.00 SGD per sqm"]];
    for (const [turn, [why, told]] of Object.entries(noPrice).entries()) {
      const item = items[turn % 2];
      await typeWords("typed-other-item", "sqm " + item[0]);
      await saysWhy(flow, why, told, item, OVER_TYPED);
      expected["typed-other-item"] = ["sqm " + item[0], "33.00", "330.00"];
      await check("after a yes the server had no price for");
      same((await lineOf("typed-other-item"))[0], "plat-alu", "a yes without a price changed the item of the line");
    }

    // Yes: the row is the item, at its price, also when staff were already typing in another row.
    await typeWords("typed-other-item", "sqm " + WOOD + ", by the door");
    await asks("sqm " + WOOD, "45.00 SGD per sqm", OVER_TYPED);
    await answer(YES);
    expected["typed-other-item"] = ["sqm " + WOOD + ", by the door", "45.00", "450.00"];
    await check("after a yes");
    same(await lineOf("typed-other-item"), ["plat-wood", "sqm " + WOOD + ", by the door", true], "the line of Quote Basis after a yes");
    let letAnswer;
    const held = new Promise((resolve) => { letAnswer = resolve; });
    await page.route("**/api/line-items/listed-item", async (route) => { await held; await route.continue(); }, { times: 1 });
    await staff.typeInOutput(page, "detail", "description", "sqm " + WOOD, { saved: false });
    await page.locator(`tr[data-output-row="${await staff.outputIndex(page, "typed")}"] [data-output-edit-field="quantity"]`).click();
    const answered = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/line-items/listed-item");
    letAnswer();
    await answered;
    await page.waitForTimeout(500); // longer than the page waits before it looks again
    assert(await question.isHidden(), "the question opened over a cell staff were typing in");
    await page.locator("[data-output-editor-field]").first().press("Escape");
    await asks("sqm " + WOOD, "45.00 SGD per sqm", "Yes gives the row that price. No keeps the new words, and you type the price.");
    await answer(YES);
    expected.detail = ["sqm " + WOOD, "45.00", "1,620.00"];
    await check("after a yes for a row at its list price");
    same(await lineOf("detail"), ["plat-wood", `[ sqm ${WOOD} ]`, false], "the line of a row in the item's own name");

    // Its own item's words, and words that are no listed item, ask nothing.
    await typeWords("typed-other-item", WOOD + ", by the back door");
    await typeWords("typed-own", "Storage room glass door with lock");
    await flow.idle();
    assert(await question.isHidden(), "the page asks about words that are no other listed item");
    expected["typed-other-item"] = [WOOD + ", by the back door", "???", "???"];
    expected["typed-own"] = ["Storage room glass door with lock", "70.00", "70.00"];
    await check("after words that ask nothing");
    // A line that had no item becomes one the same way.
    await typeWords("typed-own", "Synthetic cafe chair, white");
    await asks("nos. synthetic cafe chair", "6.00 SGD per nos", "Yes gives the row that price in place of SGD 70.00. No keeps SGD 70.00 with the new words.");
    await answer(YES);
    expected["typed-own"] = ["Synthetic cafe chair, white", "6.00", "6.00"];
    await check("after a yes for a line without an item");
    await page.locator("#resetOutputButton").click();
    await page.locator("#confirmResetDraftButton").click();
    await flow.idle();
    expected["typed-other-item"] = ["sqm " + WOOD + ", by the door", "45.00", "450.00"];
    await check("after Reset Draft");

    await flow.checkExcelIsOutput(await flow.excel());
    await run.openPanel(page, "basis");
    await flow.confirmPricing();
    await check("after another Confirm");
    const id = await flow.quoteId();
    await flow.openBrowser();
    await run.openDashboardQuote(flow.page, id);
    await run.openPanel(flow.page, "output");
    same(await shown(flow.page), expected, "Output in another browser");

    // The quote changed elsewhere: this page can no longer take a price, and says that too.
    question = flow.page.locator("#resetDraftConfirmModal");
    await typeWords("detail", "sqm " + HIGH);
    await saysWhy(flow, "This quote changed in another tab or session. Reopen it to see the latest version, then select the match again. Code: BASIS_STALE. Row 3: Unit price is required.",
      json(409, { status: "conflict", reason_code: "quote_draft_stale", errors: ["changed"], page_saves_checked: true }), items[0],
      "Yes gives the row that price. No keeps the new words, and you type the price.");
  },

  // A quote in another currency than its price list: a typed price is said in the currency it was typed in. Its company is
  // picked and typed, not loaded: the server writes the rows of such a quote's Excel anew.
  async currency() {
    const { page, flow } = await start(["detail", "typed"], async (upload) => {
      await upload.locator("#quoteCurrency").selectOption("USD");
      await upload.locator("#quoteExchangeRate").fill("0.5");
    }, false);
    await flow.confirmPricing();
    await staff.typeInOutput(page, "typed", "unit_price_override", "12.5");
    await run.openPanel(page, "basis");
    same(await said(flow, "typed", ...ASKED.typed.slice(0, 2)), "It keeps its typed price, 12.50 USD per sqm.", "the preview of a typed price");
    same(await said(flow, "detail", ...ASKED.detail.slice(0, 2)), ASKED.detail[2], "the preview of a price of the list");
    await flow.confirmPricing();
    same(await shown(page), { detail: [ASKED.detail[1], "20.00", "720.00"], typed: [ASKED.typed[1], "12.50", "450.00"] }, "Output after Re");
    await flow.checkExcelIsOutput(await flow.excel());
  },

  // Every road to a price: what the preview says of it is what the next Confirm gives.
  async promised() {
    const ids = ["detail", "words-typed", "own", "ticked-back", "other-item", "typed", "included", "typed-own"];
    const { page, flow } = await start(ids);
    await flow.confirmPricing();
    await staff.typeInOutput(page, "words-typed", "description", "Platform as agreed", { saved: false });
    await staff.typeInOutput(page, "typed", "unit_price_override", "12.5", { saved: false });

    // An item counted in another unit: after a yes the row, and its line, have its unit too.
    await staff.typeInOutput(page, "detail", "description", "Forklift, with driver", { saved: false });
    const question = page.locator("#resetDraftConfirmModal");
    await question.waitFor({ state: "visible", timeout: 15000 });
    same((await question.innerText()).replace(/\s+/g, " ").trim(), 'OUTPUT Change this row to the listed item? The new words match "Forklift", 80.00 SGD per hour. Yes gives the row that price '
      + "and the unit hour. No keeps the new words, and you type the price. No, keep it Yes, change it", "the question about an item in another unit");
    await page.locator("#confirmResetDraftButton").click();
    await question.waitFor({ state: "hidden", timeout: 5000 });
    await flow.idle();

    await run.openPanel(page, "basis");
    const LIFT = 'Price: 80.00 SGD per hour, from "Forklift".', CHAIR = 'Price: 6.00 SGD per nos, from "nos. synthetic cafe chair".';
    const WHITE = "synthetic cafe chair, \u767d\u8272"; // "white" in Chinese
    for (const [id, message, text, size, price] of [
      ["own", "a cafe chair in white", "synthetic cafe chair, white", {}, CHAIR], // it had no item, and was ticked
      ["words-typed", "make it 9 sqm", ALU, { quantity: 9 }, "The row keeps the words typed in Output: type its price there."],
      ["ticked-back", "a forklift with driver for 2 hours", "Forklift, with driver", { unit: "hour", quantity: 2 }, LIFT],
      ["other-item", "a forklift for 3 hours", "Forklift", { unit: "hour", quantity: 3 }, LIFT],
      ["typed", ...ASKED.typed.slice(0, 2), {}, ASKED.typed[2]],
      ["included", "in white, in Chinese, and 6 of them", WHITE, { quantity: 6 }, CHAIR],
    ]) same(await said(flow, id, message, text, size), price, "what the preview says of the price of " + id);
    await flow.confirmPricing();
    const expected = { detail: ["Forklift, with driver", "80.00", "2,880.00"], "other-item": ["Forklift", "80.00", "240.00"], "words-typed": ["Platform as agreed", "???", "???"],
      "ticked-back": ["Forklift, with driver", "80.00", "160.00"], own: ["synthetic cafe chair, white", "6.00", "12.00"], typed: [ASKED.typed[1], "12.50", "450.00"],
      "typed-own": ["Storage room door with lock", "-", "Price to be discussed"], included: [WHITE, "6.00", "36.00"] };
    same(await shown(page), expected, "Output after Re");
    await staff.typeInOutput(page, "words-typed", "unit_price_override", "44");
    expected["words-typed"] = ["Platform as agreed", "44.00", "396.00"];
    await flow.checkExcelIsOutput(await flow.excel());

    // Another analysis: the price staff typed on a line to which Re only added words stays, and the findings name it.
    await flow.analyseAgain(cannedDraft(ids.map((id) => LINES[id])));
    const finding = await page.evaluate(() => state.analysisFindings.filter((entry) => entry.id === "typed-prices").map((entry) => entry.text).join(" "));
    assert(finding.startsWith(`Re-Analyse put its own words or section back and kept the prices given for yours: "sqm synthetic carpet tile" (SGD 12.50, given for "${ASKED.typed[1]}")`), "the findings do not name the kept price", finding);
    await staff.decideAll(page);
    await flow.confirmPricing();
    same((await shown(page)).typed, ["sqm synthetic carpet tile", "12.50", "450.00"], "the typed price after another analysis");
  },
};

try {
  await parts[part]();
  // On a fast computer a whole part can fall in one minute: too many saves fail here, whether or not the app refused one.
  assert(!run.saves.tooMany(), "too many saves");
  run.finish({ part, saves: run.saves.totals() });
} catch (error) {
  if (run.saves.tooMany()) console.error(run.saves.tooMany());
  run.fail(error);
} finally {
  await run.close();
}
