// The exchange rate of a quote in another currency than its pricing reference, from Upload to the Excel (#443 rows 23,
// 24, 16 and 9, #209 row 63). One line costs SGD 100. Synthetic data, no paid AI.
// Run one part: node scripts/playwright-exchange-rate.mjs new|picked|pickedOverNewer|pickedRate|old|changed.
import fs from "node:fs/promises";
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const PARTS = ["new", "picked", "pickedOverNewer", "pickedRate", "old", "changed"], part = PARTS.find((name) => name === process.argv[2]);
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
const RATE_MISSING = "This step is blocked. Complete Upload details: Exchange rate above 0. Code: NEEDS_INPUT.";
// Upload's button starts the analysis of a new quote.
const RATE_MISSING_NEW = RATE_MISSING.replace("This step is", "AI analysis");
const RATE_IS_FOR_THE_PICKED = "Quote could not be saved. The exchange rate on the Upload step is for the pricing reference picked there. Press Next there to use that one, "
  + "or choose this quote's own pricing reference again and enter its rate.";
const ASKED = "This quote is in USD at an exchange rate of 1: SGD 100 is charged as USD 100. If that is wrong, type the rate on the Upload step, press Next, "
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
// Next that stays on Upload, with what it says. A greyed Next still answers with its reason, once a running save is done.
const refused = async (page) => {
  await page.waitForFunction(() => !appIsBusy() && !state.customerStepCheckpointSaveBusy, null, { timeout: 60000 });
  await page.locator("#sideNextButton").click({ force: true });
  await page.waitForFunction(() => (stepMessagePopup.isOpen() || state.activeSidePanel !== "images") && !appIsBusy(), null, { timeout: 30000 });
  same(await page.evaluate(() => state.activeSidePanel), "images", "Next left Upload");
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
const fromUploadToOutput = async (flow) => {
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
async function withAnotherReference(flow, { code, cost, name = "Other" }) {
  const { page } = flow, { items, tax } = await reference(page);
  const other = await run.api(page, "POST", "/api/settings/pricing-references", { id: "synthetic-" + name.toLowerCase(), label: "Synthetic " + name, tax, currency: code,
    items: items.map(({ sale_unit_price, ...item }) => ({ ...item, internal_cost: cost })) });
  same(other.status, 200, "the second pricing reference was not saved");
  await page.reload();
  await page.waitForFunction(() => !state.isBooting && state.pricingReferences.length > 1 && !appIsBusy(), null, { timeout: 60000 });
}

// A pricing reference picked on Upload stays picked over a look at Settings and a refresh, each before Next.
async function lookAround(flow, label) {
  const { page } = flow, basis = page.locator("#selectedPricingReferenceSummary"), waits = "Selected. Continue to apply this pricing reference.";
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
  await page.waitForFunction(() => !appIsBusy() && (state.activeSidePanel !== "basis" || stepMessagePopup.isOpen()), null, { timeout: 60000 });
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
    await run.buildToBasis(page, { atUpload: async () => {
      same(await box(page), "1", "the rate is not 1 in the pricing reference's own currency");
      await currency(page, "USD");
      same([await box(page), await refused(page)], ["", RATE_MISSING_NEW], "a new currency does not ask for its rate");
      await rate(page, "0.75");
      await currency(page, "THB");
      same([await box(page), await refused(page)], ["", RATE_MISSING_NEW], "the rate typed for USD stayed for THB");
      // A code that is not three letters says so. Staff may fill in another box first: the cursor stays where they type.
      await currency(page, "__CUSTOM__");
      await page.locator("#quoteCurrencyCustom").fill("12");
      const unused = 'Currency "12" is not used: a custom currency needs its three letters, such as JPY. Type them, or choose a currency from the list. This quote is still in THB.';
      same([await refused(page), await page.locator("#sideNextButton").getAttribute("title")], [`AI analysis blocked. ${unused} Code: NEEDS_INPUT.`, unused],
        "a custom currency of the wrong shape does not say why");
      await page.locator("#knownDetails").pressSequentially("Synthetic hall");
      same(await page.locator("#knownDetails").inputValue(), "Synthetic hall", "typing in another box moved the cursor to the currency");
      await currency(page, "USD");
      same(await box(page), "0.75", "the rate typed for USD did not come back");
    } });
    await staff.toOutput(page);
    await check(flow, "USD", [75], [75, 6.75, 81.75], "on a new quote");
    // A currency chosen on a finished quote: later steps wait for its rate. 1 typed on purpose is taken.
    await run.openPanel(page, "images");
    await currency(page, "EUR");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "a finished quote does not ask for the rate of its new currency");
    await rate(page, "1");
    await fromUploadToOutput(flow);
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
    await run.openPanel(page, "images");
    await currency(page, "THB");
    same([await box(page), await refused(page)], ["", RATE_MISSING], "an opened copy does not ask for the rate of its new currency");
    await flow.refresh();
    await flow.idle();
    same([await flow.quoteId(), await box(page)], [copy, ""], "a refresh of the copy typed a rate");
    const { commercials } = await savedQuote(page, copy);
    same([commercials.currency, commercials.exchange_rate, commercials.grand_total], ["EUR", 1, 109], "the copy was worked out with a rate nobody typed");
    await dismiss(page);
    await rate(page, "26.5");
    await fromUploadToOutput(flow);
    await check(flow, "THB", [2650], [2650, 238.5, 2888.5], "on the copy, once its rate is typed");
  },

  // A finished quote in USD. Staff choose THB and pick another pricing reference: until the quote's own two currencies have a
  // rate, the saved quote stays in USD, whatever the box says for the picked one, also after Dashboard and a refresh.
  async picked(flow) {
    const { page } = flow;
    await withAnotherReference(flow, { code: "AUD", cost: 100 });
    await run.buildToBasis(page, { atUpload: async () => {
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
      // Leaving drops what is picked, so that is asked first (#209).
      await page.locator("#confirmResetDraftButton").click({ timeout: 15000 });
      await page.waitForFunction(() => !appIsBusy() && (state.activeAppView === "dashboard" || !elements.excelGeneratingModal.hidden), null, { timeout: 60000 });
      const words = await page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingModal.innerText.replace(/\s+/g, " ")));
      assert(words.includes(RATE_IS_FOR_THE_PICKED), "leaving for the Dashboard does not say what to do " + when, words);
      await page.locator("#excelGeneratingCloseButton").click();
      await stillInUsd(when);
    };
    await run.openPanel(page, "images");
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
    await fromUploadToOutput(flow);
    await check(flow, "THB", [2650], [2650, 238.5, 2888.5], "once its rate is typed");
    await run.openPanel(page, "images");
    same(await page.locator("#selectedPricingReferenceSummary").textContent(), "Managed in Settings.", "Upload still speaks of a picked pricing reference that Next took");
  },

  // Another pricing reference is picked, with its rate, and Next has not taken it. Then the quote is saved on another computer,
  // and this page is refreshed or signed in to again: the newer quote is on the page and the pick is still there, or staff read
  // that it is gone (#209 row 129).
  async pickedOverNewer(flow) {
    const { page } = flow, OWN = "Synthetic Reference", OTHER = "Synthetic Other", GONE = "Synthetic Gone";
    const IS_GONE = "The pricing reference picked on Upload is no longer there, so the quote stays with the one it had. Pick another there if it should not. Code: PRICING_REFERENCE_UNAVAILABLE.";
    const WAITS = "Selected. Continue to apply this pricing reference.", TAKEN = "Managed in Settings.";
    await withAnotherReference(flow, { code: "AUD", cost: 100 });
    await run.buildToBasis(page, { atUpload: async () => {
      await pick(page, OWN);
      await currency(page, "USD");
      await rate(page, "0.75");
    } });
    await staff.toOutput(page);
    await flow.idle();
    const id = await flow.quoteId(), other = await flow.secondBrowser(id);
    const seen = () => page.evaluate(() => ({ view: state.activeAppView, step: state.activeSidePanel, details: elements.knownDetails.value, rows: state.outputRows.length > 0,
      list: elements.profileSelect.selectedOptions[0]?.textContent, below: document.querySelector("#selectedPricingReferenceSummary").textContent, box: elements.quoteExchangeRate.value,
      waits: Boolean(state.pricingReferenceSelectionIntent), rate: collectQuoteExchangeRate(), dialog: elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingMessage.textContent }));
    await run.openPanel(other.page, "images");
    const savedElsewhere = async (selector, value) => {
      await flow.idle();
      await other.refresh();
      await other.page.locator(selector).fill(value);
      await other.page.locator(selector).press("Tab");
      await other.idle();
    };
    const refresh = () => flow.refresh(), signIn = async () => { await page.context().clearCookies(); await flow.signInAgain(); };
    const expectSeen = async (when, expected, sentence = "") => {
      await flow.idle();
      const sorted = (values) => Object.entries(values).sort();
      same([sorted(await seen()), await said(page)], [sorted({ view: "quote", step: "images", rows: true, waits: false, rate: 0.75, dialog: "", ...expected }), sentence], "the page does not hold what it should " + when);
    };
    const pickOther = async (at = page) => {
      await run.openPanel(at, "images");
      await pick(at, OTHER);
      await rate(at, "0.66");
    };

    await pickOther();
    const stays = { list: OTHER, below: WAITS, box: "0.66", waits: true };
    for (const [way, leave] of [["a refresh", refresh], ["a new sign-in", signIn], ["another refresh", refresh]]) {
      await savedElsewhere("#knownDetails", "Typed before " + way);
      await leave();
      await expectSeen("after " + way, { ...stays, details: "Typed before " + way });
    }
    const details = "Typed before another refresh";

    // The other computer changes the quote's own rate. Next asks before it takes the pick, and without the pick that rate shows.
    await savedElsewhere("#quoteExchangeRate", "0.8");
    await refresh();
    await expectSeen("once the quote's own rate changed", { ...stays, details, rate: 0.8 });
    const before = (await savedQuote(page, id)).draft_version;
    await page.locator("#sideNextButton").click();
    await page.locator("#quoteDependencyConfirmModal").waitFor({ state: "visible", timeout: 15000 });
    same(await page.locator("#quoteDependencyConfirmTitle").textContent(), "Apply changed pricing reference?", "Next does not ask before it takes the pick");
    await page.keyboard.press("Escape");
    await expectSeen("once Next was not meant", { list: OWN, below: TAKEN, box: "0.8", details, rate: 0.8 });
    same((await savedQuote(page, id)).draft_version, before, "the pick changed the saved quote before Next took it");

    // The picked one is deleted meanwhile. It is said, also where a new sign-in would open the Dashboard.
    for (const [way, leave, newer] of [["a refresh", refresh, "0.9"], ["a new sign-in", signIn, "0.95"], ["a new sign-in with nothing saved elsewhere", signIn, ""]]) {
      await withAnotherReference(flow, { code: "AUD", cost: 100, name: "Gone" });
      await flow.idle();
      await pick(page, GONE);
      await rate(page, "0.6");
      if (newer) await savedElsewhere("#quoteExchangeRate", newer);
      const { body: { save_revision: revision } } = await run.api(other.page, "GET", "/api/settings/pricing-references/synthetic-gone?source=company");
      same((await run.api(other.page, "DELETE", `/api/settings/pricing-references/synthetic-gone?source=company&save_revision=${encodeURIComponent(revision)}`)).status, 200, "the picked pricing reference was not deleted");
      await leave();
      await expectSeen("once the picked one is gone, after " + way, { list: OWN, below: TAKEN, box: newer || "0.95", details, rate: Number(newer || "0.95") }, IS_GONE);
      await dismiss(page);
    }

    // The newer version may only be looked at: no Next takes a pick there.
    await pickOther();
    await savedElsewhere("#knownDetails", "Typed before it was view only");
    const quote = "**/api/quote-sessions/" + id, viewOnly = async (route) => {
      const answer = await route.fetch(), body = await answer.json();
      await route.fulfill({ response: answer, json: { ...body, quote_session: { ...body.quote_session, view_only: true } } });
    };
    await page.route(quote, viewOnly);
    await refresh();
    await flow.idle();
    same(await page.evaluate(() => [state.quoteViewOnly, state.pricingReferenceSelectionIntent, elements.knownDetails.value]), [true, null, "Typed before it was view only"], "a pick waits on a quote that may only be looked at");
    await page.unroute(quote, viewOnly);
    await dismiss(page);
    await staff.toDashboard(page);
    await run.openDashboardQuote(page, id);

    // The other computer takes the same one: nothing is picked any more.
    await pickOther();
    await flow.idle();
    await other.refresh();
    await pickOther(other.page);
    await rate(other.page, "0.7");
    await other.page.locator("#sideNextButton").click();
    await other.page.locator("#confirmQuoteDependencyChangeButton").click();
    await other.idle();
    await refresh();
    await expectSeen("once the other computer took the same one", { list: OTHER, below: TAKEN, box: "0.7", details: "Typed before it was view only", rows: false, rate: 0.7 });
  },

  // A pricing reference is picked on Upload and the page is refreshed. The first rate typed for it changes nothing of the quote, so
  // nothing is saved, and a version saved on another computer meanwhile is no conflict (#209 row 134).
  async pickedRate(flow) {
    const { page } = flow, OTHER = "Synthetic Other", DETAILS = "Typed on the other computer";
    await withAnotherReference(flow, { code: "AUD", cost: 100 });
    await run.buildToBasis(page, { atUpload: async () => {
      await pick(page, "Synthetic Reference");
      // Staff chose the currency the prices are in, so its rate is 1 and nobody typed one.
      for (const code of ["USD", "SGD"]) await currency(page, code);
    } });
    await staff.toOutput(page);
    await flow.idle();
    const id = await flow.quoteId(), other = await flow.secondBrowser(id), saves = [];
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname.startsWith("/api/quote-sessions")) saves.push(request.url()); });
    const seen = () => page.evaluate(() => ({ list: elements.profileSelect.selectedOptions[0]?.textContent, box: elements.quoteExchangeRate.value, details: elements.knownDetails.value,
      rate: collectQuoteExchangeRate(), typed: quoteCommercialFieldIsTouched("quoteExchangeRate"), dialog: elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingMessage.textContent }));
    await run.openPanel(page, "images");
    await flow.idle();
    const { details } = await seen();
    await pick(page, OTHER);
    await flow.refresh();
    await flow.idle();
    await run.openPanel(other.page, "images");
    await other.page.locator("#knownDetails").fill(DETAILS);
    await other.page.locator("#knownDetails").press("Tab");
    await other.idle();
    const { draft_version: version } = await savedQuote(page, id);
    saves.length = 0;
    for (const typed of ["0.66", "0.67"]) {
      await rate(page, typed);
      // A change is saved 0.65 seconds after it.
      await page.waitForTimeout(1500);
      await flow.idle();
      same([saves, await seen()], [[], { list: OTHER, box: typed, details, rate: 1, typed: false, dialog: "" }], `a rate of ${typed} for the picked pricing reference counts as a change of the quote`);
    }
    await flow.refresh();
    await flow.idle();
    same([saves, await seen(), (await savedQuote(page, id)).draft_version], [[], { list: OTHER, box: "0.67", details: DETAILS, rate: 1, typed: false, dialog: "" }, version], "the newer version is not on the page after a refresh");

    // Next takes the pick and its rate into the quote, and staff are asked to check what they typed.
    await page.locator("#sideNextButton").click();
    await page.locator("#confirmQuoteDependencyChangeButton").click();
    await flow.idle();
    same([await seen(), await said(page)], [{ list: OTHER, box: "0.67", details: DETAILS, rate: 0.67, typed: true, dialog: "" }, "Check the quote's commercial details first."], "Next did not take the picked pricing reference with its rate");
  },

  // A quote saved before at a rate of 1 says so when it is opened, after a refresh and at Confirm. Staff follow the message
  // on the quote; on a copy they say that 1 is right.
  async old(flow) {
    const { page } = flow;
    await run.buildToBasis(page);
    // Finished, as that quote was: its company, logo and profile are this one's.
    await staff.toOutput(page);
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
    await run.openPanel(page, "images");
    await rate(page, "0.75");
    await fromUploadToOutput(flow);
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
    await run.finishDetails(page);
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
    await run.buildToBasis(page, { atUpload: () => pick(page, "Synthetic Reference") });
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
    await run.openPanel(page, "images");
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
    await next(flow, "basis");
    await staff.toDashboard(page);

    await run.openDashboardQuote(page, copy);
    await dismiss(page);
    await run.openPanel(page, "images");
    await page.locator("#resetImagesButton").click();
    const asked = await page.locator("#resetDraftConfirmDetail").textContent();
    await page.locator("#confirmResetDraftButton").click();
    await flow.idle();
    // Its rows are still priced with the list as it was, so the card stays in SGD, and the save is not refused.
    same([asked.includes("pricing reference's"), await page.evaluate(() => [collectQuoteCurrency(), collectQuoteExchangeRate(), state.outputRows.length > 0]), await said(page)],
      [false, ["SGD", 1, true], ""], "Reset Draft took the quote to the currency of its changed list");
    await page.locator("#imageInput").setInputFiles({ name: "again.png", mimeType: "image/png", buffer: await run.png(page, 800, 600) });
    await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
    await currency(page, "USD");
    same(await box(page), "", "Reset Draft put in a 1 for the currency of the changed list");
    await pick(page, "Synthetic Other");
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
