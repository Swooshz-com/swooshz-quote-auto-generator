// The exchange rate of a quote in another currency than its pricing reference, from Customer to the Excel (#443 rows 23,
// 24, 16 and 9, #209 row 63). One line costs SGD 100. Synthetic data, no paid AI.
// Run one part: node scripts/playwright-exchange-rate.mjs new|picked|old|changed.
import fs from "node:fs/promises";
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const PARTS = ["new", "picked", "old", "changed"], part = PARTS.find((name) => name === process.argv[2]);
assert(part, "say which part to run: " + PARTS.join(" or "));
const run = new SyntheticQuoteRun("exchange-rate-" + part);
const staff = new OutputStaff(run);
const WALL = "nos. synthetic timber wall", DOOR = "Hidden storage door", PAINTED = DOOR + ", painted white";
const LINES = [{ id: "wall", section: "Synthetic Structures", text: WALL, quantity: 1, unit: "nos", keyword: "synthetic-structures-synthetic-timber-wall" },
  { id: "door", section: "Bespoke Works", text: DOOR, quantity: 1, unit: "nos" }].filter(({ id }) => part === "old" || id === "wall");
const ITEM = { section: "Synthetic Structures", id: LINES[0].keyword, description: WALL, unit_hint: "nos", internal_cost: 100, gst_multiplier: 1, markup_multiplier: 1,
  sale_unit_price: 100, default_quantity: 1, default_quote_amount: 100, remarks: [], extra_values: [], aliases: [], match_terms: ["synthetic timber wall"], object_families: ["synthetic_timber_wall"] };
// The app puts these on every quote.
const SERVICES = ["Lump sum for project management", "Waste disposal / Recycling at production venue"];
const RATE_MISSING = "This step is blocked. Complete Customer details: Exchange rate above 0. Code: NEEDS_INPUT.";
const RATE_IS_FOR_THE_PICKED = "Quote could not be saved. The exchange rate on the Customer step is for the pricing reference picked there. Press Next there to use that one, "
  + "or choose this quote's own pricing reference again and enter its rate.";
const ASKED = "This quote is in USD at an exchange rate of 1: SGD 100 is charged as USD 100. If that is wrong, type the rate on the Customer step, press Next, "
  + "then press Confirm Quotation Basis on the Quote Basis step and make the Excel again.";
const AT_CONFIRM = `Check the exchange rate. ${ASKED} If 1 is right, press Confirm Quotation Basis again. Code: NEEDS_INPUT.`;

const said = (page) => page.evaluate(() => (stepMessagePopup.isOpen() ? document.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim() : ""));
const box = (page) => page.locator("#quoteExchangeRate").inputValue();
const currency = (page, code) => page.locator("#quoteCurrency").selectOption(code);
const pick = (page, label) => page.locator("#profileSelect").selectOption({ label });
const picked = (page) => page.locator("#profileSelect option:checked").textContent();
const rate = async (page, value) => {
  await page.locator("#quoteExchangeRate").fill(value);
  await page.locator("#quoteExchangeRate").press("Tab");
};
// Next that stays on Customer, with what it says. A greyed Next still answers with its reason, once a running save is done.
const refused = async (page) => {
  await page.waitForFunction(() => !appIsBusy() && !state.customerStepCheckpointSaveBusy, null, { timeout: 60000 });
  await page.locator("#sideNextButton").click({ force: true });
  await page.waitForFunction(() => (stepMessagePopup.isOpen() || state.activeSidePanel !== "customer") && !appIsBusy(), null, { timeout: 30000 });
  same(await page.evaluate(() => state.activeSidePanel), "customer", "Next left Customer");
  const words = await said(page);
  await page.locator("#stepMessagePopupClose").click();
  return words;
};
const next = async (flow, to) => {
  await flow.page.locator("#sideNextButton").click();
  await flow.page.waitForFunction((name) => state.activeSidePanel === name && !appIsBusy(), to, { timeout: 60000 })
    .catch(async () => assert(false, "Next did not open " + to, [await flow.page.evaluate(() => state.activeSidePanel), await said(flow.page)]));
  await flow.idle();
};
const fromCustomerToOutput = async (flow) => {
  await next(flow, "quote_company");
  await next(flow, "basis");
  await staff.toOutput(flow.page);
};
// The quote's amounts on Output and in a new Excel.
async function check(flow, code, amounts, totals, when, words = LINES.map(({ text }) => text)) {
  const money = (value) => value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const { rows, cards } = await flow.output();
  const shown = Object.fromEntries(rows.map(([, description, , , amount]) => [description, amount]));
  same(words.map((text) => shown[text]), amounts.map(money), "Output does not hold the expected amounts " + when);
  same(cards.Total, `${code} ${money(totals[2])}`, "Output does not hold the expected total " + when);
  const read = await flow.readFile("xlsx", await flow.excel());
  same(read.rows.map((row) => [row.description.join(" "), row.amount]).sort(), [...words.map((text, index) => [text, amounts[index]]), ...SERVICES.map((text) => [text, "Included"])].sort(),
    "the Excel does not hold the expected amounts " + when);
  same(read.totals.map((row) => [row.amount, row.currency]), totals.map((amount) => [amount, code]), "the Excel does not hold the expected totals " + when);
}

const reference = async (page) => (await run.api(page, "GET", "/api/settings/pricing-references/synthetic-reference?source=company")).body.pricing_reference;
// A second pricing reference with the same items at another cost.
async function withAnotherReference(flow, { code, cost }) {
  const { page } = flow, { items, tax } = await reference(page);
  const other = await run.api(page, "POST", "/api/settings/pricing-references", { id: "synthetic-other", label: "Synthetic Other", tax, currency: code,
    items: items.map(({ sale_unit_price, ...item }) => ({ ...item, internal_cost: cost })) });
  same(other.status, 200, "the second pricing reference was not saved");
  await page.reload();
  await page.waitForFunction(() => !state.isBooting && state.pricingReferences.length > 1 && !appIsBusy(), null, { timeout: 60000 });
}

// A pricing reference picked on Customer stays picked over Back and Next, a look at Settings and a refresh, each before Next.
async function lookAround(flow, label) {
  const { page } = flow, basis = page.locator("#selectedPricingReferenceSummary"), waits = "Selected. Continue to apply this pricing reference.";
  await page.locator("#sideBackButton").click();
  await page.waitForFunction(() => state.activeSidePanel === "images", null, { timeout: 30000 });
  await next(flow, "customer");
  same(await picked(page), label, "the picked pricing reference was lost on Back");
  await page.locator("#settingsButton").click();
  await page.locator("#pricingReferenceModal").waitFor({ state: "visible" });
  await page.locator("#pricingReferenceCloseButton").click();
  await page.locator("#pricingReferenceModal").waitFor({ state: "hidden" });
  same(await picked(page), label, "the picked pricing reference was lost in Settings");
  await flow.refresh();
  await flow.idle();
  same([await picked(page), await basis.textContent()], [label, waits], "the picked pricing reference was lost on a refresh");
}

const savedQuote = async (page, id) => (await run.api(page, "GET", "/api/quote-sessions/" + id)).body.quote_session;
const dismiss = async (page) => { if (await said(page)) await page.locator("#stepMessagePopupClose").click(); };
const doubleClick = (button) => button.click({ clickCount: 2 });
const confirmAsks = async (flow, when, press) => {
  const { page } = flow;
  await dismiss(page);
  await run.openPanel(page, "basis");
  await flow.idle();
  await press(page.locator("#sideNextButton"));
  await page.waitForFunction(() => !appIsBusy() && (state.activeSidePanel === "output" || stepMessagePopup.isOpen()), null, { timeout: 60000 });
  same([await page.evaluate(() => state.activeSidePanel), await said(page)], ["basis", AT_CONFIRM], "Confirm does not ask about a rate of 1 " + when);
};
// Keys on Confirm: one held down, which the browser repeats, and one pressed twice.
const keyHeld = (key) => async (button) => {
  await button.focus();
  for (let repeat = 0; repeat < 45; repeat += 1) {
    await button.page().keyboard.down(key);
    await new Promise((resolve) => setTimeout(resolve, 33));
  }
  await button.page().keyboard.up(key);
};
const keyTwice = (key) => async (button) => { for (let press = 0; press < 2; press += 1) await button.press(key); };
// The browser, not the page, notes when each of these comes: a hand does not wait for a slow page between two presses.
const doubleClickOfAHand = async (button, browser) => {
  const { x, y, width, height } = await button.boundingBox(), sent = [];
  for (const [type, clickCount] of [["mousePressed", 1], ["mouseReleased", 1], ["mousePressed", 2], ["mouseReleased", 2]]) {
    sent.push(browser.send("Input.dispatchMouseEvent", { type, clickCount, x: x + width / 2, y: y + height / 2, button: "left" }));
    await new Promise((resolve) => setTimeout(resolve, 75));
  }
  await Promise.all(sent);
};
const onASlowPage = (page, press) => async (button) => {
  const browser = await page.context().newCDPSession(page);
  await browser.send("Emulation.setCPUThrottlingRate", { rate: 20 });
  await press(button, browser);
  await browser.send("Emulation.setCPUThrottlingRate", { rate: 1 });
};
const openSaying = async (flow, id, words, when) => {
  await run.openDashboardQuote(flow.page, id);
  same(await said(flow.page), words, "the opened quote does not say what it should " + when);
};
// A quote as the page of version 9dfb600 saved it: USD chosen and the rate left at the 1 it showed, one Output row with other
// words, a quantity of 2 and USD 40 typed. It takes the place of a quote made here and has that one's id, files and analysis.
async function asSavedBefore(page, id) {
  const before = JSON.parse(await fs.readFile(new URL("../tests/fixtures/quote-saved-at-rate-1.json", import.meta.url), "utf8"));
  const now = await savedQuote(page, id), { quoteDetails, images, selectedPresetValue, originalAnalysisSnapshot } = now.draft_state;
  const customerStepCheckpoint = { ...now.draft_state.customerStepCheckpoint, ...before.draft_state.customerStepCheckpoint };
  Object.assign(before.draft_state.quoteDetails.company, Object.fromEntries(Object.entries(quoteDetails.company).filter(([key]) => key.startsWith("logo"))));
  before.draft_state.quoteDetails.commercial_snapshot.pricing_basis.digest = quoteDetails.commercial_snapshot.pricing_basis.digest;
  const saved = await run.api(page, "POST", "/api/quote-sessions", { ...before, session_id: id, quote_company_profile: now.quote_company_profile,
    expected_draft_version: now.draft_version, draft_state: { ...before.draft_state, images, selectedPresetValue, originalAnalysisSnapshot, customerStepCheckpoint } });
  same(saved.status, 200, "the quote of the version before was not saved: " + JSON.stringify(saved.body));
}

const parts = {
  // A rate is asked for every other currency, and SGD 100 at 0.75 is USD 75 up to the Excel.
  async new(flow) {
    const { page } = flow;
    await run.buildToBasis(page, { atCustomer: async () => {
      same(await box(page), "1", "the rate is not 1 in the pricing reference's own currency");
      await currency(page, "USD");
      same([await box(page), await refused(page)], ["", RATE_MISSING], "a new currency does not ask for its rate");
      await rate(page, "0.75");
      await currency(page, "THB");
      same([await box(page), await refused(page)], ["", RATE_MISSING], "the rate typed for USD stayed for THB");
      // A code that is not three letters says so. Staff may fill in another box first: the cursor stays where they type.
      await currency(page, "__CUSTOM__");
      await page.locator("#quoteCurrencyCustom").fill("12");
      const unused = 'Currency "12" is not used: a custom currency needs its three letters, such as JPY. Type them, or choose a currency from the list. This quote is still in THB.';
      same([await refused(page), await page.locator("#sideNextButton").getAttribute("title")], [`This step is blocked. ${unused} Code: NEEDS_INPUT.`, unused],
        "a custom currency of the wrong shape does not say why");
      await page.locator("#showName").fill("");
      await page.locator("#showName").pressSequentially("Synthetic Show");
      same(await page.locator("#showName").inputValue(), "Synthetic Show", "typing in another box moved the cursor to the currency");
      await currency(page, "USD");
      same(await box(page), "0.75", "the rate typed for USD did not come back");
    } });
    await staff.toOutput(page);
    await check(flow, "USD", [75], [75, 6.75, 81.75], "on a new quote");
    // A currency chosen on a finished quote: later steps wait for its rate. 1 typed on purpose is taken.
    await run.openPanel(page, "customer");
    await currency(page, "EUR");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "a finished quote does not ask for the rate of its new currency");
    await rate(page, "1");
    await fromCustomerToOutput(flow);
    await check(flow, "EUR", [100], [100, 9, 109], "at a typed rate of 1");
    const id = await flow.quoteId();
    await staff.toDashboard(page);
    await openSaying(flow, id, "", "with 1 typed");
    // A copy opens by itself and keeps that 1 for EUR only: another currency chosen on it waits for its rate, also after a
    // refresh, and until then the saved copy is the one in EUR.
    await staff.toDashboard(page);
    const copy = await flow.duplicate(id), words = await said(page);
    assert(words.startsWith("Quote copied.") && !words.includes("exchange rate"), "the copy asks about the 1 staff typed", words);
    await dismiss(page);
    await run.openPanel(page, "customer");
    await currency(page, "THB");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "an opened copy does not ask for the rate of its new currency");
    await flow.refresh();
    await flow.idle();
    same([await flow.quoteId(), await box(page)], [copy, ""], "a refresh of the copy typed a rate");
    const { commercials } = await savedQuote(page, copy);
    same([commercials.currency, commercials.exchange_rate, commercials.grand_total], ["EUR", 1, 109], "the copy was worked out with a rate nobody typed");
    await dismiss(page);
    await rate(page, "26.5");
    await fromCustomerToOutput(flow);
    await check(flow, "THB", [2650], [2650, 238.5, 2888.5], "on the copy, once its rate is typed");
  },

  // A finished quote in USD. Staff choose THB and pick another pricing reference: until the quote's own two currencies have a
  // rate, the saved quote stays in USD, whatever the box says for the picked one, also after Dashboard and a refresh.
  async picked(flow) {
    const { page } = flow;
    await withAnotherReference(flow, { code: "AUD", cost: 100 });
    await run.buildToBasis(page, { atCustomer: async () => {
      assert(await picked(page) !== "Synthetic Reference", "the list already shows the pricing reference to pick");
      await pick(page, "Synthetic Reference");
      await lookAround(flow, "Synthetic Reference");
      await currency(page, "USD");
      await rate(page, "0.75");
    } });
    await staff.toOutput(page);
    await check(flow, "USD", [75], [75, 6.75, 81.75], "on the finished quote");
    const id = await flow.quoteId();
    const stillInUsd = async (when) => {
      await flow.idle();
      const { commercials, draft_state: { quoteDetails } } = (await run.api(page, "GET", "/api/quote-sessions/" + id)).body.quote_session;
      same([quoteDetails.currency, quoteDetails.exchange_rate, commercials.currency, commercials.grand_total], ["USD", 0.75, "USD", 81.75], "the saved quote is no longer the one in USD " + when);
    };
    const dashboardIsHeld = async (when) => {
      await page.locator("#backToDashboardButton").click();
      await page.waitForFunction(() => !appIsBusy() && (state.activeAppView === "dashboard" || !elements.excelGeneratingModal.hidden), null, { timeout: 60000 });
      const words = await page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingModal.innerText.replace(/\s+/g, " ")));
      assert(words.includes(RATE_IS_FOR_THE_PICKED), "leaving for the Dashboard does not say what to do " + when, words);
      await page.locator("#excelGeneratingCloseButton").click();
      await stillInUsd(when);
    };
    await run.openPanel(page, "customer");
    await currency(page, "THB");
    await stillInUsd("once THB is chosen");
    await pick(page, "Synthetic Other");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "Next does not wait for the rate of the picked pricing reference");
    await dashboardIsHeld("with the box empty");
    await rate(page, "22");
    await stillInUsd("once a rate is typed for the picked pricing reference");
    await dashboardIsHeld("with the box full");
    await rate(page, "");
    await flow.refresh();
    await flow.idle();
    await stillInUsd("after a refresh");
    same([await picked(page), await box(page)], ["Synthetic Other", ""], "a refresh changed what was picked, or its empty rate");
    await pick(page, "Synthetic Reference");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "a rate of 1 nobody typed is in the box");
    await rate(page, "26.5");
    await fromCustomerToOutput(flow);
    await check(flow, "THB", [2650], [2650, 238.5, 2888.5], "once its rate is typed");
    await run.openPanel(page, "customer");
    same(await page.locator("#selectedPricingReferenceSummary").textContent(), "Managed in Settings.", "Customer still speaks of a picked pricing reference that Next took");
  },

  // A quote saved before at a rate of 1 says so when it is opened, after a refresh and at Confirm. Staff follow the message
  // on the quote; on a copy they say that 1 is right.
  async old(flow) {
    const { page } = flow;
    await run.buildToBasis(page);
    const id = await flow.quoteId();
    await staff.toDashboard(page);
    await asSavedBefore(page, id);
    await page.reload();
    await page.waitForFunction(() => !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
    const copy = await flow.duplicate(id), words = await said(page);
    assert(words.startsWith("Quote copied.") && words.includes(ASKED), "the opened copy does not say in one message that it is copied and at which rate", words);
    await dismiss(page);
    await staff.toDashboard(page);

    await openSaying(flow, id, ASKED, "as the version before saved it");
    await flow.refresh();
    same(await said(page), ASKED, "a refresh does not say it again");
    // Neither a double click nor a key held down or pressed twice answers it. A refresh forgets that it was asked.
    for (const [when, press] of [["on the quote", doubleClick], ["with Enter held down", keyHeld("Enter")], ["with Space held down", keyHeld(" ")],
      ["at Enter pressed twice", keyTwice("Enter")], ["at Space pressed twice", keyTwice(" ")]]) {
      await confirmAsks(flow, when, press);
      same(await page.evaluate(() => state.rateOfOneMeant), [], "a rate of 1 was taken as meant " + when);
      await flow.refresh();
    }
    await run.openPanel(page, "customer");
    await rate(page, "0.75");
    await fromCustomerToOutput(flow);
    await check(flow, "USD", [75, 80], [155, 13.95, 168.95], "after the message was followed", [WALL, PAINTED]);
    await staff.toDashboard(page);
    await openSaying(flow, id, "", "with its rate typed");
    await staff.toDashboard(page);

    // The second press of a double click is not an answer, also where the page is so slow that it gets to it much later. A later
    // press is, and the quote keeps it.
    await run.moveTo(page, "203.0.113.22");
    await openSaying(flow, copy, ASKED, "as a copy");
    await confirmAsks(flow, "at a double click on a slow page", onASlowPage(page, doubleClickOfAHand));
    await flow.idle();
    same((await savedQuote(page, copy)).draft_state.rateOfOneMeant, undefined, "a double click on a slow page said that 1 is right");
    await page.waitForFunction(() => performance.now() - state.rateOfOneAskedAt > 1000, null, { timeout: 30000 });
    // By keyboard only.
    await page.locator("#sideNextButton").press("Enter");
    await page.waitForFunction(() => state.activeSidePanel === "output" && !appIsBusy(), null, { timeout: 60000 });
    await flow.idle();
    await check(flow, "USD", [100, 80], [180, 16.2, 196.2], "after staff said that 1 is right", [WALL, PAINTED]);
    await staff.toDashboard(page);
    await openSaying(flow, copy, "", "once staff said that 1 is right");
    await run.openPanel(page, "basis");
    await staff.toOutput(page);
  },

  // An admin moves the SGD list of a finished quote to USD, and staff choose lists and currencies again: after a refresh, and
  // after Reset Draft on a copy, the box holds no 1 for two currencies that nobody typed a rate for.
  async changed(flow) {
    const { page } = flow;
    await withAnotherReference(flow, { code: "SGD", cost: 100 });
    await run.buildToBasis(page, { atCustomer: () => pick(page, "Synthetic Reference") });
    await staff.toOutput(page);
    const id = await flow.quoteId();
    await staff.toDashboard(page);
    const copy = await flow.duplicate(id);
    await dismiss(page);
    await staff.toDashboard(page);
    const chooseSgdAgain = async () => {
      await flow.refresh();
      await flow.idle();
      await dismiss(page);
      await currency(page, "SGD");
      await flow.idle();
    };
    await run.openDashboardQuote(page, id);
    await run.openPanel(page, "customer");
    await currency(page, "USD");
    await flow.idle();
    await flow.changeReference({ currency: "USD" });
    await chooseSgdAgain();
    await flow.refresh();
    await flow.idle();
    await dismiss(page);
    await pick(page, "Synthetic Reference");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "after a refresh the 1 of SGD prices counts for USD prices");
    await rate(page, "1.35");
    await next(flow, "quote_company");
    await staff.toDashboard(page);

    await run.openDashboardQuote(page, copy);
    await dismiss(page);
    await run.openPanel(page, "customer");
    // Next asks for every box Reset Draft empties, so the same words are typed again.
    const boxes = ["#clientNameEditor", "#clientAttentionEditor", "#clientTitleEditor", "#clientAddressEditor", "#projectTitleEditor", "#showName", "#projectNumberEditor"];
    const words = await Promise.all(boxes.map((name) => page.locator(name).evaluate((node) => node.value ?? node.innerText)));
    await page.locator("#clearCustomerButton").click();
    await page.locator("#confirmResetDraftButton").click();
    await flow.idle();
    for (const [index, name] of boxes.entries()) await page.locator(name).fill(words[index]);
    await pick(page, "Synthetic Other");
    await next(flow, "quote_company");
    await run.openPanel(page, "customer");
    await currency(page, "USD");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "Reset Draft put in a 1 for the currency of the changed list");
  },
};

try {
  await run.start(cannedDraft(LINES), { storage: "sqlite", catalogueItems: [ITEM] });
  await run.seedDatabase();
  await parts[part](new QuoteFlow(run, await run.signedInPage()));
  run.finish({ part });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
