// Refreshing, closing and leaving the page (#209 rows 29 and 34), in the real UI in a real browser: what staff changed is
// there afterwards, or they are told, and nobody reads of another tab's change when there was none. Someone else's change is
// still found. Synthetic data, mocked AI reply, loopback only, no paid AI.
import fs from "node:fs/promises";
import path from "node:path";
import { SyntheticQuoteRun, assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";
import { SavedChanges } from "./lib/saved-changes.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { SlowAnswer } from "./lib/slow-answer.mjs";
import { signIn } from "./internal-password-browser-test.mjs";

const run = new SyntheticQuoteRun("leaving-the-page");
const changes = new SavedChanges(run);
const { lines, output, dialog } = SavedChanges;
const SECTION = "Synthetic Floors";
const LINES = ["carpet", "deck", "vinyl", "tile", "edge"];
const scenario = { basis_chat_reply: true, raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "synthetic-floors", title: SECTION, lines: LINES.map((id, index) => ({
    id, tag: "Include", text: `sqm synthetic carpet tile`, quantity: index + 2, unit: "sqm", confidence_pct: 95, pricing_keyword: "synthetic-floors-synthetic-carpet-tile" })) }],
  line_items: LINES.map((id, index) => ({ source_basis_line_id: id, section: SECTION, description: "sqm synthetic carpet tile", quantity: index + 2, unit: "sqm",
    pricing_keyword: "synthetic-floors-synthetic-carpet-tile" })),
} };
const SAVE_ROUTE = /\/api\/quote-sessions(\/line-decisions|\/pricing-selections)?$/;
const CHANGED_ELSEWHERE = "changed in another tab or session";
const HEADER = "x-sqag-page-saves";

// Every fault is listed, so one run names them all.
const wrong = [];
const check = (ok, what, seen) => { if (!ok) wrong.push({ what, seen }); };
const same = (actual, expected, what) => check(JSON.stringify(actual) === JSON.stringify(expected), what, { actual, expected });

const booted = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 }).catch(async (error) => {
  throw new Error("the page stayed busy: " + JSON.stringify(await page.evaluate(() => [state.isBooting, state.activeJob, state.quoteSessionRestoreBusy, elements.excelGeneratingMessage.textContent])) + error.message);
});
const watchErrors = (page) => { page.on("pageerror", (error) => run.pageErrors.push(error.message)); page.on("dialog", (box) => box.accept().catch(() => {})); return page; };
// Loaded, and what the page saves by itself as it loads is saved.
const settled = async (page) => { await booted(page); await page.waitForTimeout(400); await changes.idle(page); };
const refresh = async (page) => { await page.reload(); await settled(page); };
const close = (page) => page.locator("#excelGeneratingCloseButton").click();
const tags = (page) => page.evaluate(() => Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines || []).map((line) => [line.id, normalizeBasisTag(line.tag)])));
const sizes = (page) => page.evaluate(() => Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines || []).map((line) => [line.id, String(line.quantity)])));
const saved = async (quoteId) => Object.fromEntries((await run.record(quoteId)).draft_state.quoteBasisSections.flatMap((section) => section.lines).map((line) => [line.id, [line.tag, String(line.quantity)]]));
// The saves of this part are its own: they never wait for the pace of the ones before them.
const freshPace = (page) => page.evaluate(() => { quoteSavePace.times = []; });
const untag = async (page, id) => { await freshPace(page); await run.tag(page, id, "Exclude"); };
const tabRecords = (page) => page.evaluate(() => Object.keys(localStorage).filter((key) => /^swooshz_(quote_session|own_quote_saves)/.test(key)).map((key) => key.split(":")));
const tabId = (page) => page.evaluate(() => browserTabRecovery.id);
// The quote copy and the names of the files this browser stores for one tab.
const keptOf = async (page, id) => ({ copies: (await tabRecords(page)).filter(([, tab]) => tab === id).length, files: await page.evaluate(async (tab) => {
  const db = await openSessionFileDb();
  return new Promise((resolve, reject) => {
    const files = db.transaction(QUOTE_SESSION_FILE_STORE_NAME).objectStore(QUOTE_SESSION_FILE_STORE_NAME).getAll(sessionFileTabRange(tab));
    files.onsuccess = () => resolve(files.result.map((file) => file.name));
    files.onerror = () => reject(files.error);
  });
}, id) });
// The tab was last open so many days ago, and this page opens the app again: its clean-up has run.
const daysLater = async (page, id, days) => {
  await page.evaluate(([tab, away]) => localStorage.setItem("swooshz_tab_seen_v1:" + tab, String(Date.now() - away * 86400000)), [id, days]);
  await refresh(page);
  await page.waitForTimeout(1500);
};

// This page's saves never leave it. A browser sends the last save of a closing page past every test hook, so it is done here.
// waiting: they get no answer, not even a failure, whose dialog would close an open box or cover the page.
const cutOff = (page, { waiting = false } = {}) => page.evaluate((hangs) => {
  const real = window.realFetch = window.fetch;
  window.fetch = (url, options) => (options?.method !== "POST" || !String(url).includes("/api/quote-sessions") ? real(url, options)
    : hangs ? new Promise(() => {}) : Promise.reject(new TypeError("Synthetic: cut off")));
}, waiting);

// The next saves of this browser arrive, and their answers never do. Returns what ends it.
const unheard = async (page, times = 1) => {
  let left = times;
  const handler = async (route) => {
    if (route.request().method() !== "POST" || left <= 0) return route.fallback();
    left -= 1;
    await route.fetch();
    return route.abort();
  };
  await page.context().route(SAVE_ROUTE, handler);
  return () => page.context().unroute(SAVE_ROUTE, handler);
};

// The server has this. A loaded computer can take a moment.
const reaches = async (quoteId, id, value, what) => {
  const has = async () => (await saved(quoteId))[id].includes(value);
  for (let tries = 0; tries < 40 && !await has(); tries += 1) await new Promise((resolve) => setTimeout(resolve, 250));
  check(await has(), what);
};
// Waits for the message, and closes it.
const heard = async (page) => {
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
  const said = await dialog(page);
  await close(page);
  return said;
};
const setVisibility = (page, value) => page.evaluate((shown) => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => shown });
  document.dispatchEvent(new Event("visibilitychange"));
}, value);
// The eight quick saves are used up: the next one waits for its 3.5 seconds.
const usedPace = (page) => page.evaluate(() => { quoteSavePace.times = Array(QuoteSavePace.AT_ONCE).fill(Date.now()); });

// A saved quote on Quote Basis, reopened from the Dashboard so that nothing is waiting.
const quoteOnBasis = async (page) => {
  await run.buildToBasis(page);
  await run.tickOpenLines(page);
  await changes.idle(page);
  const quoteId = await page.evaluate(() => state.quoteSessionId);
  await changes.toDashboard(page);
  await changes.modify(page, quoteId, "basis");
  return quoteId;
};
// possibleMatches: a line that three items of the catalogue fit, so its price is asked for by Confirm once staff choose one.
const STOOLS = [1, 2, 3].map((n) => ({ category_order: 1, item_order: 100 + n, section: SECTION, default_quantity: 1, default_quote_amount: 13 + n, internal_cost: 10,
  gst_multiplier: 1, markup_multiplier: 1.3, remarks: [`lounge stool ${n} inch`], extra_values: [], id: "synthetic-floors-lounge-stool-" + n, description: `nos. lounge stool ${n} inch`,
  unit_hint: "nos", aliases: [`nos. lounge stool ${n} inch`], sale_unit_price: 13 + n, match_terms: ["synthetic floors", `lounge stool ${n} inch`], object_families: [] }));
const start = async ({ possibleMatches = false } = {}) => {
  if (possibleMatches) {
    scenario.raw.quote_basis_sections[0].lines.push({ id: "stool", tag: "Review", text: "Lounge stool for guests", quantity: 4, unit: "nos", confidence_pct: 95, pricing_keyword: "" });
    scenario.raw.line_items.push({ source_basis_line_id: "stool", section: SECTION, description: "Lounge stool for guests", quantity: 4, unit: "nos", pricing_keyword: "" });
  }
  await run.start(scenario, possibleMatches ? { catalogueItems: STOOLS } : {});
  const page = watchErrors(await run.signedInPage());
  return { page, quoteId: await quoteOnBasis(page) };
};
const newTab = async (page) => {
  const next = watchErrors(await page.context().newPage());
  await next.goto(run.server.baseUrl + "/");
  await settled(next);
  await changes.toDashboard(next);
  return next;
};
const closeTab = async (page) => {
  const closed = page.waitForEvent("close", { timeout: 15000 });
  await page.close({ runBeforeUnload: true });
  await closed;
};
// Someone else changes the quote, from a browser of their own.
let others = 10;
const someoneElse = async (quoteId, id) => {
  others += 1;
  const page = watchErrors(await run.signedInPage({ address: "192.0.2." + others }));
  await changes.modify(page, quoteId, "basis");
  await run.tag(page, id, "Exclude");
  await changes.idle(page);
  same((await saved(quoteId))[id][0], "Exclude", "someone else's change did not reach the server");
  await page.context().close();
};

// A refresh, whatever the last save was doing.
async function refreshing() {
  const { page, quoteId } = await start();
  // The save still waits for its moment.
  await untag(page, "carpet");
  await refresh(page);
  same([await dialog(page), (await tags(page)).carpet, (await saved(quoteId)).carpet[0]], ["", "Exclude", "Exclude"], "a change right before a refresh");

  // The save arrived, its answer never did, and staff changed more before the refresh.
  await freshPace(page);
  const undo = await unheard(page);
  await untag(page, "deck");
  const said = await heard(page);
  check(said.includes("cannot tell whether your last change was saved") && !said.includes(CHANGED_ELSEWHERE), "the words of a lost answer", said);
  same((await saved(quoteId)).deck[0], "Exclude", "the server does not hold the save whose answer was lost");
  await undo();
  await untag(page, "vinyl");
  await changes.idle(page);
  same([await dialog(page), (await saved(quoteId)).vinyl[0]], ["", "Exclude"], "the next save after a lost answer");

  // The same, and the refresh comes before the next save.
  const again = await unheard(page);
  await untag(page, "tile");
  await heard(page);
  await changes.typeSize(page, "edge", "17");
  await again();
  await refresh(page);
  const now = await saved(quoteId);
  same([await dialog(page), now.tile[0], now.edge[1], (await sizes(page)).edge], ["", "Exclude", "17", "17"], "a refresh after a lost answer and one more change");

  // An answer that is still on its way when staff refresh.
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await page.context().route(SAVE_ROUTE, async (route) => {
    const answer = await route.fetch();
    await held;
    return route.fulfill({ response: answer }).catch(() => {});
  }, { times: 1 });
  await freshPace(page);
  const asked = page.waitForRequest((request) => request.method() === "POST" && SAVE_ROUTE.test(new URL(request.url()).pathname));
  await changes.typeSize(page, "vinyl", "18");
  await asked;
  await reaches(quoteId, "vinyl", "18", "the save on its way did not reach the server");
  await refresh(page);
  release();
  same([await dialog(page), (await sizes(page)).vinyl, (await saved(quoteId)).vinyl[1]], ["", "18", "18"], "a refresh while the save was on its way");
  await changes.typeSize(page, "vinyl", "19");
  await changes.idle(page);
  same([await dialog(page), (await saved(quoteId)).vinyl[1]], ["", "19"], "the first change after that refresh");

  // The save arrived unheard, and staff put the old words back: the server still has the new ones, so that is a change.
  const title = page.locator("#knownDetails");
  const onServer = async () => (await run.record(quoteId)).draft_state.quoteDetails.project.known_details;
  await run.openPanel(page, "images");
  await title.fill("Synthetic title one");
  await changes.idle(page);
  const unheardTitle = async (words) => {
    await freshPace(page);
    const over = await unheard(page);
    await title.fill(words);
    await heard(page);
    await over();
    same(await onServer(), words, "a save whose answer was lost did not arrive");
  };
  await unheardTitle("Synthetic title two");
  await title.fill("Synthetic title one");
  await changes.idle(page);
  same([await dialog(page), await onServer()], ["", "Synthetic title one"], "the old words put back after a lost answer");
  // The same, and the page is refreshed before that one could go.
  await unheardTitle("Synthetic title three");
  await cutOff(page);
  await title.fill("Synthetic title one");
  await refresh(page);
  same([await dialog(page), await title.inputValue(), await onServer()], ["", "Synthetic title one", "Synthetic title one"], "the old words put back and a refresh after a lost answer");

  // Put back to what the quote was when staff opened it, and left another way before the next save: Back, a closed tab
  // opened again with Modify quote, and Logout. Each keeps the last words typed.
  const putBack = async (tabOf, words) => {
    await changes.toDashboard(tabOf);
    await changes.modify(tabOf, quoteId, "images");
    await freshPace(tabOf);
    const over = await unheard(tabOf);
    await tabOf.locator("#knownDetails").fill(words);
    await heard(tabOf);
    await over();
    same(await onServer(), words, "a save whose answer was lost did not arrive");
  };
  const typeOldWords = (tabOf) => tabOf.locator("#knownDetails").fill("Synthetic title one");
  await putBack(page, "Synthetic title four");
  await usedPace(page);
  await typeOldWords(page);
  await changes.toDashboard(page);
  same(await onServer(), "Synthetic title one", "the old words put back, then Back to Dashboard");
  await putBack(page, "Synthetic title five");
  await cutOff(page);
  await typeOldWords(page);
  const closedId = await tabId(page);
  await closeTabKeeping(page);
  // Logout in another tab asks about it, on the same day and days later, and the copy is still there.
  const logout = new LogoutPage(tab);
  const logoutAsks = async (when) => {
    const asked = await logout.press();
    check(!asked.signedOut && asked.loss === "Work in another tab is not saved and may be lost.", "Logout with the old words put back in a closed tab, " + when, asked);
    if (!asked.signedOut) await logout.cancel();
  };
  await logoutAsks("the same day");
  await daysLater(tab, closedId, 3);
  check((await keptOf(tab, closedId)).copies > 0, "the old words put back in a closed tab are gone after three days");
  await logoutAsks("three days later");
  await changes.toDashboard(tab);
  await changes.modify(tab, quoteId, "images");
  await settled(tab);
  same([await dialog(tab), await tab.locator("#knownDetails").inputValue(), await onServer()], ["", "Synthetic title one", "Synthetic title one"], "the old words put back in a closed tab, then Modify quote");
  await putBack(tab, "Synthetic title six");
  await usedPace(tab);
  await typeOldWords(tab);
  const out = await logout.press();
  same([out.signedOut, await onServer()], [true, "Synthetic title one"], "the old words put back, then Logout");
}

// What is still open in a box when the page is left.
async function typing() {
  const { page, quoteId } = await start();
  const openSize = async (id, value) => {
    await freshPace(page);
    await (await run.basisControl(page, id, "[data-basis-quantity-edit]")).click();
    await page.locator("#basisReviewSurface .basis-quantity-input").first().fill(value);
  };
  await openSize("carpet", "21");
  await refresh(page);
  same([await dialog(page), (await sizes(page)).carpet, (await saved(quoteId)).carpet[1]], ["", "21", "21"], "a size still open in its box at a refresh");

  await openSize("deck", "abc");
  await refresh(page);
  const said = await dialog(page);
  check(said.startsWith('Not saved: You were typing "abc" when this page was left, and it was not saved. Enter it again.'), "a size that is no number at a refresh", said);
  same((await saved(quoteId)).deck[1], "3", "a size that is no number changed the quote");
  await close(page);
  await refresh(page);
  same(await dialog(page), "", "what was typed is said once");

  // Closed with such a box: a new tab says it over the Dashboard's Modify, and the change before it is there.
  await untag(page, "vinyl");
  await openSize("tile", "none");
  await cutOff(page, { waiting: true });
  await closeTabKeeping(page);
  const next = tab;
  await changes.modify(next, quoteId, "basis");
  await settled(next);
  check((await dialog(next)).includes('You were typing "none"'), "an open box of a closed tab", await dialog(next));
  await close(next);
  same([(await tags(next)).vinyl, (await saved(quoteId)).vinyl[0]], ["Exclude", "Exclude"], "the change before the open box");

  // The sign-in ended, and staff refresh. The new one opens the Dashboard, so the message names the quote.
  await freshPace(next);
  await (await run.basisControl(next, "edge", "[data-basis-quantity-edit]")).click();
  await next.locator("#basisReviewSurface .basis-quantity-input").first().fill("soon");
  await next.context().clearCookies();
  await next.reload();
  await signIn(next, run.server.baseUrl);
  await settled(next);
  const again = await dialog(next);
  check(await next.evaluate(() => state.activeAppView) === "dashboard" && /^Not saved: You were typing "soon" in quote Ref [A-Z0-9-]+ when this page was left/.test(again), "an open box and a new sign-in", again);
  if (again) await close(next);
  await changes.modify(next, quoteId, "basis");

  // Output: a price that is a number is entered, one that is not is said.
  await run.tickOpenLines(next);
  await run.confirm(next);
  await next.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(next);
  const openPrice = async (id, value) => {
    await freshPace(next);
    const index = await next.evaluate((wanted) => state.outputRows.findIndex((row) => row.source_basis_line_id === wanted), id);
    await next.locator(`tr[data-output-row="${index}"] [data-output-edit-field="unit_price_override"]`).first().click();
    await next.locator("[data-output-editor-field]").first().fill(value);
  };
  const price = async (id) => (await output(next)).find((row) => row[0] === id)[6];
  await openPrice("carpet", "41.5");
  await refresh(next);
  same([await dialog(next), await price("carpet")], ["", 41.5], "a price still open in its cell at a refresh");
  const before = await price("deck");
  await openPrice("deck", "abc");
  await refresh(next);
  check((await dialog(next)).includes('You were typing "abc"'), "a price that is no number at a refresh", await dialog(next));
  same(await price("deck"), before, "a price that is no number changed the row");
  await close(next);

  await pricesBesideAnOpenBox(next, quoteId, openPrice);

  // One price was saved unheard, the next one never left, and a third box is open and empty as the browser drops the tab,
  // which writes nothing: both prices are there afterwards.
  const over = await unheard(next);
  await openPrice("carpet", "77");
  await next.keyboard.press("Enter");
  await heard(next);
  await over();
  await cutOff(next);
  await openPrice("deck", "88");
  await next.keyboard.press("Enter");
  await changes.idle(next);
  if (await dialog(next)) await close(next);
  await openPrice("tile", "");
  await setVisibility(next, "hidden");
  await next.waitForTimeout(300);
  await next.evaluate(() => {
    const dropped = Object.entries(localStorage);
    window.addEventListener("pagehide", () => { localStorage.clear(); dropped.forEach(([key, value]) => localStorage.setItem(key, value)); });
  });
  await refresh(next);
  const savedPrice = (await run.record(quoteId)).draft_state.outputRows.find((row) => row.source_basis_line_id === "deck").unit_price_override;
  same([await dialog(next), await price("carpet"), await price("deck"), Number(savedPrice)], ["", 77, 88, 88], "a price that never left, with another box open as the tab was dropped");
}

// A price just entered, and the next price box opened with no price in it: that box holds the save back, and the save goes
// as soon as the box is closed, however that happens and whatever the save was waiting for.
async function pricesBesideAnOpenBox(page, quoteId, openPrice) {
  const enter = async (id, value) => { await openPrice(id, value); await page.keyboard.press("Enter"); };
  const onServer = async (id) => Number((await run.record(quoteId)).draft_state.outputRows.find((row) => row.source_basis_line_id === id).unit_price_override);
  const boxHoldsBack = () => page.evaluate(() => Boolean(activeOutputEditor) && commitActiveOutputEditor({ commit: false }) === "blocked");
  const arrives = async (id, value, what) => {
    await page.waitForTimeout(1000);
    await changes.idle(page);
    same([await onServer(id), await dialog(page)], [value, ""], what);
  };
  // To another tab at once, and back.
  const hideWithABoxOpen = async (value) => {
    await enter("carpet", value);
    await openPrice("tile", "");
    same(await page.evaluate(() => quoteSessionDraftSaveTimer?.kind), "timer", "no save was waiting beside the box");
    await setVisibility(page, "hidden");
    await page.waitForTimeout(1000);
    check(await boxHoldsBack(), "the box holds nothing back, so this checks nothing");
  };
  await hideWithABoxOpen("61");
  await setVisibility(page, "visible");
  await page.keyboard.press("Escape");
  await arrives("carpet", 61, "a price entered before another box was opened and the tab hidden");

  // The same, and Back to Dashboard straight after the box is closed.
  await hideWithABoxOpen("62");
  await setVisibility(page, "visible");
  await page.keyboard.press("Escape");
  await changes.toDashboard(page);
  same(await onServer("carpet"), 62, "the same, and Back to Dashboard");
  await changes.modify(page, quoteId, "output");

  // The same, and the page is left from there. Read before coming back, which would save it from the browser's copy.
  await hideWithABoxOpen("63");
  await page.goto("about:blank");
  for (let tries = 0; tries < 20 && await onServer("carpet") !== 63; tries += 1) await page.waitForTimeout(250);
  same(await onServer("carpet"), 63, "the same, and the page is left");
  await page.goBack();
  await settled(page);
  same(await dialog(page), "", "back on the page after that");

  // The save waits behind one still on its way, and the box is opened meanwhile.
  let arrive;
  const held = new Promise((resolve) => { arrive = resolve; });
  await page.context().route(SAVE_ROUTE, async (route) => { await held; return route.fallback(); }, { times: 1 });
  await enter("carpet", "64");
  await page.waitForFunction(() => Boolean(quoteSessionDraftSavePromise), null, { timeout: 10000 });
  await enter("deck", "65");
  await page.waitForTimeout(1000);
  await openPrice("tile", "");
  arrive();
  await page.waitForTimeout(1500);
  check(await boxHoldsBack(), "the box holds nothing back, so this checks nothing");
  await page.keyboard.press("Escape");
  await arrives("deck", 65, "a price whose save waited behind another one as a box was opened");

  // The box is of an Included line, and staff press Included in it again.
  const included = page.locator('.output-price-editor-actions button:has-text("Included")').first();
  await openPrice("tile", "");
  await included.click();
  await changes.idle(page);
  await enter("carpet", "66");
  await page.locator(`tr[data-output-row="${await page.evaluate(() => state.outputRows.findIndex((row) => row.source_basis_line_id === "tile"))}"] :is([data-output-edit-field="unit_price_override"], [data-output-price-entry])`).first().click();
  await page.waitForTimeout(1000);
  check(await boxHoldsBack(), "the box holds nothing back, so this checks nothing");
  await included.click();
  await arrives("carpet", 66, "a price entered before Included was pressed on an Included line");
}

// Closes this tab with its saves cut off, and opens another one on the Dashboard; `tab` is the new one.
let tab = null;
const closeTabKeeping = async (page, undo = () => {}) => {
  const spare = await page.context().newPage();
  await closeTab(page);
  await undo();
  watchErrors(spare);
  await spare.goto(run.server.baseUrl + "/");
  await settled(spare);
  await changes.toDashboard(spare);
  tab = spare;
};

// A tab closed right after a change, and the tab the browser brings back.
async function closing() {
  const { page, quoteId } = await start();
  const keeper = await page.context().newPage();
  // The change still waits for its turn as the tab goes. The browser finishes a request of a closed page only when asked to.
  await page.evaluate(() => {
    const real = window.fetch;
    window.fetch = (url, options) => { if (options?.method === "POST" && String(url).includes("/api/quote-sessions")) localStorage.setItem("lastSaveKept", String(options.keepalive === true)); return real(url, options); };
  });
  await usedPace(page);
  await run.tag(page, "carpet", "Exclude");
  same(await page.evaluate(() => quoteSessionDraftSaveTimer?.kind), "timer", "no save was waiting as the tab closed");
  await closeTab(page);
  const next = watchErrors(keeper);
  await next.goto(run.server.baseUrl + "/");
  await settled(next);
  await reaches(quoteId, "carpet", "Exclude", "a change right before the tab closed");
  same(await next.evaluate(() => localStorage.getItem("lastSaveKept")), "true", "the browser was not asked to finish the last save");
  await changes.toDashboard(next);
  await changes.modify(next, quoteId, "basis");
  same([await dialog(next), (await tags(next)).carpet], ["", "Exclude"], "Modify after closing the tab");

  // The save never left: the closed tab's copy is all there is, a file added just before included.
  await untag(next, "deck");
  await changes.idle(next);
  const files = await next.evaluate(() => state.images.length);
  const closedId = await tabId(next);
  const session = await next.evaluate(() => Object.fromEntries(Object.entries(sessionStorage)));
  await cutOff(next, { waiting: true });
  await run.tag(next, "vinyl", "Exclude");
  await run.openPanel(next, "images");
  await next.locator("#imageInput").setInputFiles({ name: "synthetic-added.png", mimeType: "image/png", buffer: await run.png(next, 320, 200) });
  await next.waitForFunction((count) => state.images.length === count + 1 && !appIsBusy(), files, { timeout: 30000 });
  await next.waitForTimeout(500);
  await closeTabKeeping(next);
  same((await saved(quoteId)).vinyl[0], "Include", "the cut save reached the server");
  await changes.modify(tab, quoteId, "basis");
  await settled(tab);
  same([await dialog(tab), (await tags(tab)).vinyl, (await saved(quoteId)).vinyl[0]], ["", "Exclude", "Exclude"], "Modify brings a closed tab's change back and saves it");
  const onServer = (await (await tab.request.get(run.server.baseUrl + "/api/quote-sessions/" + quoteId)).json()).quote_session;
  const added = (onServer.draft_files || []).some((file) => file.name === "synthetic-added.png" && Boolean(file.data_url));
  same([await tab.evaluate(() => state.images.every((image) => Boolean(image.data_url)) && state.images.length), added], [files + 1, true], "a file added in the closed tab");
  same((await tabRecords(tab)).filter(([, id]) => id === closedId), [], "the closed tab still has its copy");

  // "Reopen closed tab" gives the closed tab's own id back: it opens beside this one and neither takes the other's work.
  const back = await tab.context().newPage();
  await back.addInitScript((kept) => { if (!sessionStorage.length) Object.entries(kept).forEach(([key, value]) => sessionStorage.setItem(key, value)); }, session);
  watchErrors(back);
  await back.goto(run.server.baseUrl + "/");
  await settled(back);
  check(await tabId(back) !== await tabId(tab), "two tabs share one id");
  await changes.typeSize(tab, "vinyl", "27");
  await changes.idle(tab);
  await refresh(back);
  await refresh(tab);
  same([await dialog(tab), (await sizes(tab)).vinyl, (await saved(quoteId)).vinyl[1]], ["", "27", "27"], "the first tab beside the one the browser brought back");

  // Two tabs on one quote: the second one's change is found, never overwritten.
  await changes.toDashboard(back);
  await changes.modify(back, quoteId, "basis");
  await untag(tab, "tile");
  await changes.idle(tab);
  await untag(back, "edge");
  await changes.idle(back);
  check((await dialog(back)).includes(CHANGED_ELSEWHERE), "two tabs on one quote", await dialog(back));
  same([(await saved(quoteId)).tile[0], (await saved(quoteId)).edge[0]], ["Exclude", "Include"], "a tab overwrote another one's change");
}

// Back and Forward. The app's pages say no-store, so this browser loads them again; one that brings the page back as it was
// left sends that page "pagehide" and "pageshow" with persisted, which a browser under test cannot be made to do by itself.
async function backAndForward() {
  const { page, quoteId } = await start();
  const wayOut = {
    "with the page loaded again": [() => page.goto(run.server.baseUrl + "/api/health"), () => page.goBack()],
    "with the page kept": [() => page.evaluate(() => { window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })); }),
      () => page.evaluate(() => { window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })); })],
  };
  let value = 20;
  for (const [name, [leave, comeBack]] of Object.entries(wayOut)) {
    const size = async () => { await freshPace(page); value += 1; await changes.typeSize(page, "carpet", String(value)); };
    const kept = async (what) => same([await dialog(page), (await sizes(page)).carpet, (await saved(quoteId)).carpet[1]], ["", String(value), String(value)], what + " " + name);
    await size();
    await leave();
    await comeBack();
    await settled(page);
    await kept("a change before Back");
    await size();
    await changes.idle(page);
    await kept("the next change after Back");
    // The save on the way out never left.
    await size();
    await page.evaluate(() => { window.realFetch = window.fetch; });
    await cutOff(page);
    await leave();
    check((await saved(quoteId)).carpet[1] !== String(value), "the save was not cut off " + name);
    await comeBack();
    await page.evaluate(() => { if (window.realFetch) window.fetch = window.realFetch; });
    await settled(page);
    await kept("a save cut off by leaving, after Back");
  }
}

// Someone else saves too. Their change is found; a change of ours that arrived first is never called "not saved".
async function someoneElseSaves() {
  const { page, quoteId } = await start();
  // Ours is saved as the page is left, unheard; then someone else saves; then the refresh.
  const leaveUnheard = async (id) => {
    await freshPace(page);
    const undo = await unheard(page);
    await untag(page, id);
    await heard(page);
    await undo();
  };
  await leaveUnheard("carpet");
  await someoneElse(quoteId, "deck");
  await refresh(page);
  same([await dialog(page), (await tags(page)).carpet, (await tags(page)).deck], ["", "Exclude", "Exclude"], "a refresh after our save arrived and someone else saved");

  // Ours never arrived, and someone else saved: that is said, and theirs stays.
  await page.context().setOffline(true);
  await untag(page, "vinyl");
  await heard(page);
  await someoneElse(quoteId, "tile");
  await page.context().setOffline(false);
  await refresh(page);
  check((await dialog(page)).includes(CHANGED_ELSEWHERE), "a refresh after someone else saved and ours did not arrive", await dialog(page));
  same([(await tags(page)).vinyl, (await saved(quoteId)).vinyl[0], (await saved(quoteId)).tile[0]], ["Exclude", "Include", "Exclude"], "someone else's change beside ours");
  await page.locator("#reopenQuoteButton").click();
  await settled(page);
  same([await dialog(page), (await tags(page)).tile], ["", "Exclude"], "Reopen after someone else's change");

  // Ours arrived unheard, staff went on, and someone else saved in between.
  await leaveUnheard("vinyl");
  await someoneElse(quoteId, "edge");
  await untag(page, "carpet");
  await changes.typeSize(page, "carpet", "33");
  await changes.idle(page);
  check((await dialog(page)).includes(CHANGED_ELSEWHERE), "our next save over someone else's", await dialog(page));
  const now = await saved(quoteId);
  same([now.vinyl[0], now.edge[0], now.carpet[1] === "33"], ["Exclude", "Exclude", false], "our next save over someone else's change");
}

// A closed tab whose last save arrived unheard; someone else saved since: Modify and Logout have nothing to say.
async function closedAndSaved() {
  const { page, quoteId } = await start();
  const undo = await unheard(page, 20);
  await untag(page, "carpet");
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
  await closeTabKeeping(page, undo);
  await someoneElse(quoteId, "deck");
  await changes.toDashboard(tab);
  await changes.modify(tab, quoteId, "basis");
  same([await dialog(tab), (await tags(tab)).carpet, (await tags(tab)).deck], ["", "Exclude", "Exclude"], "Modify after our save arrived and someone else saved");

  // The save never arrived: Logout asks, and says how to get to it; Modify saves it; then Logout signs out.
  await untag(tab, "vinyl");
  await cutOff(tab);
  await closeTabKeeping(tab);
  const next = new LogoutPage(tab);
  const asked = await next.press();
  check(next.asks(asked, "Work in another tab is not saved and may be lost.",
    "Finish or save it in that tab first. If that tab is closed, press Modify quote on its quote in the Dashboard."), "Logout with a closed tab's unsaved change", asked);
  if (!asked.signedOut) await next.cancel();
  await changes.modify(tab, quoteId, "basis");
  await settled(tab);
  same((await saved(quoteId)).vinyl[0], "Exclude", "Modify did not save the closed tab's change");
  // A tab closed as its last save went out, which arrived: Logout has nothing to ask.
  await freshPace(tab);
  const over = await unheard(tab, 20);
  await changes.typeSize(tab, "tile", "31");
  await heard(tab);
  await closeTabKeeping(tab, over);
  await reaches(quoteId, "tile", "31", "the last save of the closed tab did not arrive");
  const out = await new LogoutPage(tab).press();
  check(out.signedOut, "Logout names work that was saved", out);
}

// The quote is deleted while a tab still has it.
async function deleted() {
  const { page, quoteId } = await start();
  const spare = await newTab(page);
  await changes.modify(spare, quoteId, "basis");
  await page.context().setOffline(true);
  for (const each of [page, spare]) {
    await untag(each, "carpet");
    await heard(each);
  }
  const other = watchErrors(await run.signedInPage({ address: "192.0.2.60" }));
  const removed = await run.api(other, "DELETE", "/api/quote-sessions/" + quoteId);
  check(removed.status === 200, "the quote was not deleted", removed);
  await page.context().setOffline(false);
  await refresh(page);
  const said = await dialog(page);
  check(said.startsWith("Quote not saved: This quote is no longer in the Dashboard: it was deleted, or you can no longer open it. Your work is still on this page. Save as a new quote to keep it. Code: NOT_FOUND."),
    "a refresh of a deleted quote", said);
  same(await page.locator("#reopenQuoteButton").isVisible(), false, "Reopen is offered for a deleted quote");
  await refresh(page);
  check((await dialog(page)).includes("no longer in the Dashboard"), "a second refresh of a deleted quote", await dialog(page));
  // The other tab was not refreshed: its next change is told so at once.
  await untag(spare, "deck");
  await spare.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
  same([await dialog(spare), await spare.locator("#reopenQuoteButton").isVisible(), await spare.locator("#saveAsNewQuoteButton").isVisible()], [said, false, true], "a change on a deleted quote");

  // Back to Dashboard asks. Cancel stays, with the ways out on screen; the other button leaves, and the work goes.
  const back = async (each) => {
    if (await dialog(each)) await close(each);
    await each.locator("#backToDashboardButton").click();
    await each.waitForFunction(() => !elements.resetDraftConfirmModal.hidden || !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
    return each.evaluate(() => (elements.resetDraftConfirmModal.hidden ? [] : [elements.resetDraftConfirmEyebrow, elements.resetDraftConfirmTitle,
      elements.resetDraftConfirmLoss, elements.resetDraftConfirmDetail, elements.confirmResetDraftButton].map((element) => element.textContent)));
  };
  const LEAVES = ["Back to Dashboard", "Leave and lose this work?", "This quote was deleted, or you can no longer open it. Your last changes to it will be lost.",
    "To keep your work, press Cancel, then Save as a new quote. Code: NOT_FOUND.", "Leave anyway"];
  const asksToLeave = await back(page);
  same(asksToLeave, LEAVES, "Back on a deleted quote with a change");
  if (asksToLeave.length) await page.locator("#cancelResetDraftButton").click();
  check((await dialog(page)).includes("no longer in the Dashboard") && await page.locator("#saveAsNewQuoteButton").isVisible(), "Cancel does not show the ways out", await dialog(page));
  same([await page.evaluate(() => state.activeAppView), (await tags(page)).carpet], ["quote", "Exclude"], "Cancel left the quote");
  await refresh(spare);
  same((await back(spare)).length, 5, "Back in the other tab");
  await spare.locator("#confirmResetDraftButton").click({ timeout: 5000 }).catch(() => check(false, "there is no way to leave a deleted quote"));
  await spare.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 15000 }).catch(() => {});
  await spare.waitForTimeout(300);
  const keptAfter = await keptOf(spare, await tabId(spare));
  // The next quote starts with the default company logo.
  same([keptAfter.copies, keptAfter.files.filter((name) => name !== "synthetic-fallback-logo.png")], [0, []], "what the browser keeps of a deleted quote staff left");
  await refresh(spare);
  same([await spare.evaluate(() => state.activeAppView), await dialog(spare)], ["dashboard", ""], "the Dashboard after leaving a deleted quote");
  if (await dialog(spare)) await close(spare);
  await changes.toDashboard(spare).catch(() => {});

  // Closed instead: Logout in another tab says the quote is gone, and a day later the copy goes.
  const closedId = await tabId(page);
  await page.goto("about:blank");
  const logout = new LogoutPage(spare);
  const asked = await logout.press();
  check(logout.asks(asked, "A quote in another tab was deleted, or you can no longer open it. Its last changes may not be saved and may be lost.",
    "If that tab is still open, Save as a new quote there keeps the work."), "Logout with the copy of a deleted quote", asked);
  if (!asked.signedOut) await logout.cancel();
  await page.goBack();
  await settled(page);
  check((await dialog(page)).includes("no longer in the Dashboard"), "Back to a deleted quote", await dialog(page));
  await page.locator("#saveAsNewQuoteButton").click();
  await page.waitForFunction((id) => state.quoteSessionId && state.quoteSessionId !== id && !appIsBusy(), quoteId, { timeout: 60000 });
  await settled(page);
  const copy = await page.evaluate(() => state.quoteSessionId);
  same([(await tags(page)).carpet, (await saved(copy)).carpet[0]], ["Exclude", "Exclude"], "the new quote does not hold the work of the deleted one");
  check((await dialog(page)).startsWith("Saved as a new quote"), "what staff read after Save as a new quote", await dialog(page));
  await close(page);

  // Nobody changed it in this tab: once it is deleted, a refresh opens the Dashboard and says nothing.
  await refresh(spare);
  await changes.modify(spare, copy, "basis");
  // Three more tabs: the AI asks something back in one, an amount is still open in its box in another, and the last one
  // hears of nothing before staff change a line.
  const [asking, typed, unaware] = [await newTab(spare), await newTab(spare), await newTab(spare)];
  for (const each of [asking, typed, unaware]) await changes.modify(each, copy, "basis");
  await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ question: "Which synthetic size?" }));
  await asking.locator('#basisReviewSurface li[data-basis-key="tile"] .basis-line-tool').click();
  await asking.locator("#basisChatPrompt").fill("Another size, please");
  await asking.locator("#basisChatSendButton").click();
  await asking.waitForFunction(() => state.basisChat.completionNotice?.kind === "clarification" && !appIsBusy(), null, { timeout: 60000 });
  await (await run.basisControl(typed, "tile", "[data-basis-quantity-edit]")).click();
  await typed.locator("#basisReviewSurface .basis-quantity-input").first().fill("none");
  await cutOff(page);
  await untag(page, "deck");
  await closeTab(page);
  await run.api(other, "DELETE", "/api/quote-sessions/" + copy);
  await spare.locator('#basisReviewSurface li[data-basis-key="tile"] .basis-line-tool').click();
  await spare.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
  await refresh(spare);
  same([await spare.evaluate(() => state.activeAppView), await dialog(spare), await spare.locator("#basisChatOverlay").isVisible()], ["dashboard", "", false], "a refresh of a deleted quote nobody changed");
  // The question, and what was typed, are not dropped with it.
  await refresh(asking);
  check((await dialog(asking)).includes("no longer in the Dashboard"), "a refresh of a deleted quote with the AI's question open", await dialog(asking));
  same(await asking.evaluate(() => [state.activeAppView, state.basisChat.completionNotice?.kind]), ["quote", "clarification"], "the AI's question on a deleted quote");
  await refresh(typed);
  check((await dialog(typed)).includes("no longer in the Dashboard"), "a refresh of a deleted quote with an open box", await dialog(typed));
  if (await dialog(typed)) await close(typed);
  const typedSaid = await heard(typed).catch(() => "");
  check(typedSaid.startsWith('Not saved: You were typing "none" when this page was left'), "what was typed on a deleted quote", typedSaid);
  // A server from before this page refuses the change without saying why: Reopen finds out that the quote is gone, and from
  // there it is as after a refresh.
  await unaware.route(SAVE_ROUTE, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const answer = await route.fetch();
    const { quote_gone: _gone, ...body } = await answer.json();
    return route.fulfill({ response: answer, json: body });
  });
  await untag(unaware, "vinyl");
  await unaware.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
  await unaware.locator("#reopenQuoteButton").click();
  await unaware.waitForFunction(() => !appIsBusy() && !elements.excelGeneratingModal.hidden, null, { timeout: 30000 });
  const gone = async (what) => same([(await dialog(unaware)).includes("no longer in the Dashboard"), await unaware.locator("#reopenQuoteButton").isVisible(), await unaware.locator("#saveAsNewQuoteButton").isVisible(),
    (await tags(unaware)).vinyl], [true, false, true, "Exclude"], what);
  await gone("Reopen on a deleted quote");
  await refresh(unaware);
  await gone("a refresh after Reopen on a deleted quote");
  // The browser ends such a tab, and another one opens the app days later: the work and the ways out are still there. A tab
  // nobody opens again keeps them for 30 days, not for ever.
  const [heldId, neverOpenedId] = [await tabId(unaware), await tabId(asking)];
  for (const each of [unaware, asking]) {
    same(await each.evaluate(() => state.pricingDraftVersion), false, "the quote can still be saved, so this checks nothing");
    await each.goto("about:blank");
  }
  const heldFiles = (await keptOf(spare, heldId)).files;
  await daysLater(spare, heldId, 3);
  same([(await keptOf(spare, heldId)).files, heldFiles.length > 0], [heldFiles, true], "the files of unsaved work on a deleted quote, three days later");
  await unaware.goBack();
  await settled(unaware);
  await gone("unsaved work on a deleted quote, three days later");
  check((await keptOf(spare, neverOpenedId)).copies > 0, "the other tab kept no copy, so this checks nothing");
  await daysLater(spare, neverOpenedId, 40);
  same(await keptOf(spare, neverOpenedId), { copies: 0, files: [] }, "unsaved work on a deleted quote, 40 days later");
  same(await back(unaware), LEAVES, "Back after Reopen on a deleted quote");
  await unaware.locator("#confirmResetDraftButton").click({ timeout: 5000 }).catch(() => {});
  await unaware.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 15000 }).catch(() => check(false, "there is no way back to the Dashboard"));
  check((await tabRecords(spare)).some(([, id]) => id === closedId), "the closed tab's copy was not there to begin with");
  // Nobody was told of the change this tab was closed with: it stays as long as one staff were told of.
  await daysLater(spare, closedId, 3);
  check((await keptOf(spare, closedId)).copies > 0, "the only copy of a change on a deleted quote is gone after three days");
  await daysLater(spare, closedId, 40);
  same(await keptOf(spare, closedId), { copies: 0, files: [] }, "the copy of a deleted quote is kept for ever");
}

// Days later, and after a release that saves another field: the copy still holds what staff changed, and nothing else.
async function later() {
  const { page, quoteId } = await start();
  const release = async (context) => {
    await context.route(/\/app\.js(\?|$)/, async (route) => {
      const answer = await route.fetch();
      const body = (await answer.text()).replace(/^function recoveryDraftValueFingerprint\(value\) \{$/m, '$&\n  if (isPlainObject(value)) value = { ...value, fieldOfTheNextRelease: "" };');
      check(body.includes("fieldOfTheNextRelease"), "the next release was not simulated");
      return route.fulfill({ response: answer, body });
    });
  };
  // Nothing was changed, someone else saved, and the release came: their quote opens, with nothing said.
  await page.goto("about:blank");
  await someoneElse(quoteId, "carpet");
  await release(page.context());
  await page.goBack();
  await settled(page);
  same([await dialog(page), (await tags(page)).carpet], ["", "Exclude"], "an unchanged quote kept over a release");

  // A change saved unheard before the release, and someone else since.
  await page.context().unroute(/\/app\.js(\?|$)/);
  await refresh(page);
  await freshPace(page);
  const undo = await unheard(page, 20);
  await untag(page, "deck");
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
  await page.goto("about:blank");
  await undo();
  await someoneElse(quoteId, "vinyl");
  await release(page.context());
  await page.goBack();
  await settled(page);
  same([await dialog(page), (await tags(page)).deck, (await tags(page)).vinyl], ["", "Exclude", "Exclude"], "a saved change kept over a release");

  // A change that never left, in a tab closed for three days.
  await untag(page, "tile");
  const closedId = await tabId(page);
  await cutOff(page);
  await closeTabKeeping(page);
  await daysLater(tab, closedId, 3);
  await changes.toDashboard(tab);
  await changes.modify(tab, quoteId, "basis");
  await settled(tab);
  same([await dialog(tab), (await saved(quoteId)).tile[0]], ["", "Exclude"], "a change of a tab closed for three days");

  // A new quote whose first save never arrived, in a tab the browser put to sleep for days: the server knows of no such
  // quote, which is no reason to drop the only copy.
  const fresh = await newTab(tab);
  await cutOff(fresh);
  await fresh.locator("#newQuoteButton").click();
  await fresh.locator("#imageInput").setInputFiles({ name: "synthetic-new.png", mimeType: "image/png", buffer: await run.png(fresh, 320, 200) });
  await fresh.locator("#fileList .file-item").first().waitFor({ state: "visible" });
  await fresh.locator("#knownDetails").fill("Synthetic new quote");
  await fresh.locator("#sideNextButton").click();
  await heard(fresh);
  await fresh.waitForFunction(() => state.quoteSessionDraftSaveStarted && !quoteSessionDraftSavePromise && !quoteSessionDraftSaveTimer, null, { timeout: 30000 });
  const [newId, newTabId] = [await fresh.evaluate(() => state.quoteSessionId), await tabId(fresh)];
  check((await fresh.request.get(run.server.baseUrl + "/api/quote-sessions/" + newId)).status() === 404, "the first save arrived, so this checks nothing");
  await fresh.goto("about:blank");
  await daysLater(tab, newTabId, 3);
  const logout = new LogoutPage(tab);
  const asked = await logout.press();
  check(logout.asks(asked, "Work in another tab is not saved and may be lost.", "Finish or save it in that tab first."), "Logout with a new quote not saved yet in another tab", asked);
  if (!asked.signedOut) await logout.cancel();
  await fresh.context().route(SAVE_ROUTE, (route) => (route.request().method() === "POST" ? route.abort() : route.fallback()));
  await fresh.goBack();
  await settled(fresh);
  same([await fresh.evaluate(() => [state.activeAppView, state.quoteSessionId, state.images.length]), await fresh.locator("#knownDetails").inputValue()],
    [["quote", newId, 1], "Synthetic new quote"], "a new quote not saved yet, days later");
  // Its tab is never opened again: the customer's name and the picture do not stay in this browser for ever.
  await fresh.goto("about:blank");
  const kept = await keptOf(tab, newTabId);
  check(kept.copies > 0 && kept.files.length > 0, "the new quote was not kept, so this checks nothing", kept);
  await daysLater(tab, newTabId, 40);
  same(await keptOf(tab, newTabId), { copies: 0, files: [] }, "a new quote never saved, 40 days later");
  const out = await logout.press();
  check(out.signedOut, "Logout asks about a new quote of a tab closed for 40 days", out);
}

// A long time offline, a tab in the background, and a server from before this page.
async function offlineAndHidden() {
  const { page, quoteId } = await start();
  await page.context().setOffline(true);
  const said = [];
  for (const id of LINES) {
    await untag(page, id);
    await page.waitForTimeout(1500);
    const words = await dialog(page);
    said.push(words);
    if (words) await close(page);
  }
  same(said.filter(Boolean).length, 1, "a long time offline is said once");
  check(said[0].includes("cannot tell whether your last change was saved") && !said[0].includes(CHANGED_ELSEWHERE), "the words of being offline", said);
  // Hours later, past every limit the page keeps.
  await page.evaluate(() => { const now = Date.now; Date.now = () => now() + 26 * 3600000; });
  await page.context().setOffline(false);
  await changes.typeSize(page, "carpet", "14");
  await changes.idle(page);
  const now = await saved(quoteId);
  same([await dialog(page), LINES.map((id) => now[id])], ["", [["Exclude", "14"], ["Exclude", "3"], ["Exclude", "4"], ["Exclude", "5"], ["Exclude", "6"]]], "the first change after a long time offline");

  // Hidden: a waiting save goes at once when its turn has come, and waits for its turn otherwise.
  const sent = [];
  page.on("request", (request) => { if (request.method() === "POST" && SAVE_ROUTE.test(new URL(request.url()).pathname)) sent.push(Date.now()); });
  const visibility = (value) => setVisibility(page, value);
  await refresh(page);
  const size = async (id, value) => { await changes.typeSize(page, id, value); return page.evaluate(() => quoteSessionDraftSaveTimer?.kind || ""); };
  await freshPace(page);
  sent.length = 0;
  same(await size("carpet", "15"), "timer", "no save was waiting");
  let from = Date.now();
  await visibility("hidden");
  await changes.idle(page);
  check(sent.length === 1 && sent[0] - from < 400, "a save waiting in a page that is hidden", { sent: sent.map((at) => at - from) });
  await visibility("visible");
  // Its eight quick ones are used up: the next waits for its 3.5 seconds, hidden or not.
  await usedPace(page);
  const before = await page.evaluate(() => quoteSavePace.waitMs());
  same(await size("deck", "16"), "timer", "no save was waiting for its turn");
  from = Date.now();
  await visibility("hidden");
  await changes.idle(page);
  check(before > 2000 && sent.length === 2 && sent[1] - from > 1500, "a hidden page went ahead of the pace", { before, sent: sent.map((at) => at - from) });
  await visibility("visible");

  // A server from before this page (a rollback) says nothing of the page's saves: the page says that it cannot tell.
  await page.context().route(/\/api\/quote-sessions/, async (route) => {
    const headers = { ...route.request().headers() };
    check(route.request().method() !== "POST" || Boolean(headers[HEADER]), "a save without its header", route.request().url());
    delete headers[HEADER];
    return route.continue({ headers });
  });
  await freshPace(page);
  const undo = await unheard(page);
  await changes.typeSize(page, "vinyl", "25");
  await heard(page);
  await undo();
  await changes.typeSize(page, "tile", "26");
  await changes.idle(page);
  await page.waitForTimeout(500);
  const older = await dialog(page);
  check(older && !older.includes(CHANGED_ELSEWHERE), "an older server's refusal is called another tab's change", older);
}

// Confirm, when its answer is lost and when it is refused with a size changed meanwhile.
async function confirming() {
  const { page, quoteId } = await start({ possibleMatches: true });
  const CONFIRM = /\/api\/quote-sessions\/pricing-selections$/;
  // Refused before anything was saved, while one size is on its way and the next waits behind it: that one goes after Confirm.
  await (await run.basisControl(page, "stool", '[data-basis-possible-match-index="0"]')).click();
  await changes.idle(page);
  let release = null;
  await page.context().route(/\/api\/quote-sessions$/, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    if (!release) await new Promise((resolve) => { release = resolve; });
    return route.fallback();
  });
  await page.context().route(CONFIRM, (route) => route.fulfill({ status: 400, json: { status: "blocked", errors: ["Synthetic refusal."], error_code: "INVALID_REQUEST" } }), { times: 1 });
  const asked = page.waitForRequest((request) => CONFIRM.test(new URL(request.url()).pathname));
  await freshPace(page);
  await changes.typeSize(page, "carpet", "19");
  for (let tries = 0; tries < 100 && !release; tries += 1) await page.waitForTimeout(50);
  await changes.typeSize(page, "deck", "23");
  await page.waitForFunction(() => !quoteSessionDraftSaveTimer, null, { timeout: 10000 });
  await run.confirm(page, { goOn: false });
  await page.waitForTimeout(300);
  release();
  await asked;
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
  await changes.idle(page);
  const now = await saved(quoteId);
  same([now.carpet[1], now.deck[1]], ["19", "23"], "sizes changed right before a refused Confirm");
  check(!(await dialog(page)).includes(CHANGED_ELSEWHERE), "a refused Confirm is called another tab's change", await dialog(page));

  // Confirm after a save whose answer was lost.
  const over = await unheard(page);
  await changes.typeSize(page, "tile", "24");
  const lost = await heard(page);
  check(!lost.includes(CHANGED_ELSEWHERE), "a lost answer is called another tab's change", lost);
  await over();
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 }).catch(() => check(false, "Confirm after a lost answer"));
  await changes.idle(page);
  same([await dialog(page), (await saved(quoteId)).tile[1]], ["", "24"], "Confirm after a lost answer said something");
  await run.openPanel(page, "basis");

  // The answer of a Confirm that went through is lost. A line ticked back in is priced by Confirm itself.
  await untag(page, "carpet");
  await changes.idle(page);
  await run.tag(page, "carpet", "Include");
  await page.context().route(CONFIRM, async (route) => { await route.fetch(); return route.abort(); }, { times: 1 });
  await run.confirm(page, { goOn: false });
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden && !appIsBusy(), null, { timeout: 30000 }).catch(() => {});
  const said = await dialog(page);
  check(!said.includes(CHANGED_ELSEWHERE), "a Confirm whose answer was lost is called another tab's change", said);
  if (said) await close(page);
  await changes.idle(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  const rows = await output(page);
  same(rows.filter(([id]) => LINES.includes(id)).map((row) => row[6] > 0), LINES.map(() => true), "the prices after Confirm again");
  same(await dialog(page), "", "Confirm again after a lost answer said something");
  same((await run.record(quoteId)).draft_state.basisConfirmed, true, "the second Confirm did not reach the quote");
}

// The browser copy and what is kept beside it do not always belong together. Then the page never goes on over newer work.
async function copies() {
  const { page, quoteId } = await start();
  const COPY = "swooshz_quote_session_v2";
  // The browser has no room for the copy: it stays as it was before the change, and the change is saved unheard.
  await page.evaluate((name) => {
    const real = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (String(key).startsWith(name)) throw new DOMException("Synthetic: full", "QuotaExceededError");
      return real.call(this, key, value);
    };
  }, COPY);
  await unheard(page);
  await untag(page, "carpet");
  await heard(page);
  await refresh(page);
  same([await dialog(page), (await tags(page)).carpet, (await saved(quoteId)).carpet[0]], ["", "Exclude", "Exclude"], "a change saved but not in the browser copy");
  await untag(page, "deck");
  await changes.idle(page);
  same([await dialog(page), (await saved(quoteId)).carpet[0], (await saved(quoteId)).deck[0]], ["", "Exclude", "Exclude"], "the next change after that");

  // A page from before this one (a rollback) wrote the copy since: the saves kept beside it are not that copy's.
  await freshPace(page);
  await page.waitForTimeout(100);
  await unheard(page);
  await untag(page, "vinyl");
  await heard(page);
  await page.goto("about:blank");
  await page.context().addInitScript((name) => {
    if (window.name === "done") return;
    window.name = "done";
    const key = Object.keys(localStorage).find((entry) => entry.startsWith(name + ":"));
    if (!key) return;
    const { page: _page, ...copy } = JSON.parse(localStorage.getItem(key));
    localStorage.setItem(key, JSON.stringify(copy));
  }, COPY);
  await page.goBack();
  await settled(page);
  check((await dialog(page)).includes(CHANGED_ELSEWHERE), "a copy an earlier page wrote, over a newer quote", await dialog(page));
}

// An Excel run saves the quote. Refreshed before the page heard of it, that is still this page's own work.
async function excel() {
  const { page, quoteId } = await start();
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  const revision = async () => (await run.record(quoteId)).updated_at;
  // The page saves the quote first; then the run saves it once more. Until the server says the run has ended, nothing here
  // reads the quote's files: Windows refuses to replace a file that is being read, and the run would fail.
  let was = "";
  let job = "";
  const startRun = async (route) => { was = was || await revision(); job = (await (await route.fetch()).json()).job_id; };
  const ranUnheard = async (what) => {
    let status = "";
    for (let tries = 0; tries < 120 && !/^(completed|failed)$/.test(status); tries += 1) {
      await page.waitForTimeout(250);
      if (job) status = (await (await page.context().request.get(`${run.server.baseUrl}/api/jobs/${job}`)).json()).status;
    }
    check(status === "completed" && await revision() !== was, what + " did not save the quote, so this checks nothing", status);
  };
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await page.context().route(/\/api\/jobs$/, async (route) => { await startRun(route); await held; return route.abort().catch(() => {}); }, { times: 1 });
  await page.locator("#sideDownloadButton").click();
  await ranUnheard("the Excel run");
  await refresh(page);
  release();
  const said = await dialog(page);
  same(said, "Excel ready: Your workbook is ready. Click Download Excel to save it.", "a refresh right after an Excel run started");
  if (said) await close(page);
  await run.openPanel(page, "basis");
  await changes.typeSize(page, "carpet", "29");
  await changes.idle(page);
  same([await dialog(page), (await saved(quoteId)).carpet[1]], ["", "29"], "the first change after that refresh");

  // The same, and the server started again meanwhile, so nobody can say how the run ended.
  await run.tickOpenLines(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  was = job = "";
  await page.context().route(/\/api\/jobs(\/|$)/, async (route) => {
    if (route.request().method() === "GET") return route.fulfill({ status: 404, json: { error: "Not found" } });
    await startRun(route);
    return route.abort().catch(() => {});
  });
  await page.evaluate(() => { const real = window.fetch; window.fetch = (url, options) => (String(url).endsWith("/api/jobs") ? (real(url, options).catch(() => {}), new Promise(() => {})) : real(url, options)); });
  await page.locator("#sideDownloadButton").click();
  await ranUnheard("the second Excel run");
  await refresh(page);
  const ended = await dialog(page);
  check(!ended.includes(CHANGED_ELSEWHERE), "an Excel run nobody can say the end of is called another tab's change", ended);
  if (ended) await close(page);
  await run.openPanel(page, "basis");
  await changes.typeSize(page, "carpet", "31");
  await changes.idle(page);
  same([await dialog(page), (await saved(quoteId)).carpet[1]], ["", "31"], "the first change after that run");

  // A run on its way changes nothing staff typed, so Logout in another tab has nothing to ask about it.
  await run.tickOpenLines(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  await page.context().unroute(/\/api\/jobs(\/|$)/);
  const next = await newTab(page);
  await page.context().route(/\/api\/jobs$/, async (route) => { await route.fetch().catch(() => {}); return new Promise(() => {}); }, { times: 1 });
  const started = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/api/jobs"));
  await page.locator("#sideDownloadButton").click();
  await started;
  await page.waitForTimeout(300);
  const out = await new LogoutPage(next).press();
  check(out.signedOut, "Logout asks about an Excel run in another tab", out);
}

// The save before Re-Analyse never arrives, and someone else saves the quote: a page that holds nothing of staff's own opens
// the quote as it is now, and says nothing of changes that would be lost.
async function nothingNew() {
  const { page, quoteId } = await start();
  const [again, back, typed] = [await newTab(page), await newTab(page), await newTab(page)];
  for (const each of [again, back, typed]) await changes.modify(each, quoteId, "basis");
  const reAnalyse = async (each) => {
    await each.locator("#analyseAgainButton").click();
    await each.locator("#analysisConfirmStartButton").click();
    await each.waitForFunction(() => !appIsBusy() && (!elements.excelGeneratingModal.hidden || stepMessagePopup.isOpen()), null, { timeout: 15000 });
    return each.evaluate(() => (elements.excelGeneratingModal.hidden ? stepMessagePopup.list.innerText : ""));
  };
  for (const each of [page, again, back, typed]) {
    await cutOff(each);
    if (each === typed) await changes.typeSize(typed, "tile", "31");
    if (each === typed) await heard(typed);
    const lost = await reAnalyse(each);
    check(lost.includes("Code: CONNECTION_LOST."), "the words of a lost save before Re-Analyse", lost);
    // The next save goes out again.
    await each.evaluate(() => { window.fetch = window.realFetch; });
  }
  await someoneElse(quoteId, "carpet");
  await refresh(page);
  same([await dialog(page), (await tags(page)).carpet], ["", "Exclude"], "a refresh with nothing new");
  await reAnalyse(again);
  same(await dialog(again), "Quote not saved: This quote changed in another tab or session. Reopen it to see the latest version, then try again. Code: BASIS_STALE.", "Re-Analyse again with nothing new");
  await back.locator("#backToDashboardButton").click();
  await back.waitForFunction(() => !appIsBusy() && (state.activeAppView === "dashboard" || !elements.excelGeneratingModal.hidden), null, { timeout: 30000 });
  same([await back.evaluate(() => state.activeAppView), await dialog(back)], ["dashboard", ""], "Back with nothing new");
  // A size typed there is staff's own.
  await refresh(typed);
  check((await dialog(typed)).includes("Reopen drops the changes on this page"), "a refresh with a change of their own", await dialog(typed));
  same((await sizes(typed)).tile, "31", "the size typed before a lost save");
}

// What staff type stays, or they are told: a Re message over a refresh, a size the quote cannot take, a closed tab's change
// that a Duplicate leaves out, and words typed on as "Quote not saved" opens.
async function typingOn() {
  const { page, quoteId } = await start();
  await page.locator('#basisReviewSurface li[data-basis-key="tile"] .basis-line-tool').click();
  await page.locator("#basisChatPrompt").fill("A darker tile, please");
  await refresh(page);
  const chat = page.locator("#basisChatPrompt");
  same([await chat.isVisible(), await chat.inputValue(), await page.evaluate(() => state.basisChat.lineIndex)], [true, "A darker tile, please", LINES.indexOf("tile")],
    "a Re message half typed before a refresh");

  // Sent, but the page was left before it got there.
  await page.route("**/api/jobs", () => {});
  await page.locator("#basisChatSendButton").click();
  await page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "starting", null, { timeout: 15000 });
  await refresh(page);
  await page.unroute("**/api/jobs");
  await page.waitForFunction(() => !state.activeJob, null, { timeout: 15000 });
  const messages = await page.locator("#basisChatMessages .basis-chat-message").allInnerTexts();
  same(messages.slice(-2).map((message) => message.split(/\n+/).at(-1)), ["A darker tile, please", "Your Re message was not sent, or its reply is no longer there. Send it again. Code: NOT_FOUND."], "a Re message that never got there");
  await page.locator("#basisChatCloseButton").click();

  const notice = () => page.evaluate(() => (stepMessagePopup.isOpen() ? stepMessagePopup.text : ""));
  await (await run.basisControl(page, "tile", "[data-basis-quantity-edit]")).click();
  const size = page.locator("#basisReviewSurface .basis-quantity-input").first();
  await size.fill("7");
  await page.evaluate(() => showQuoteNotSavedModal("Synthetic refusal."));
  await page.keyboard.press("Escape");
  same([await dialog(page), await size.isVisible() && await size.inputValue()], ["", "7"], "Escape over an open size box");
  await size.fill("none");
  await page.keyboard.press("Tab");
  same([await notice(), (await sizes(page)).tile], ['"none" was not entered. Enter a quantity above 0 in sqm.', "5"], "a size the quote cannot take");

  const closing = await newTab(page);
  await changes.modify(closing, quoteId, "basis");
  await cutOff(closing);
  await untag(closing, "edge");
  await closeTab(closing);
  await changes.toDashboard(page);
  const { id: copyId, said } = await duplicateQuote(page, quoteId);
  check(said.startsWith("Some changes to the quote you copied are not saved, so the copy does not have them."), "Duplicate with a closed tab's change", said);

  await changes.toDashboard(page);
  await changes.modify(page, copyId, "images");
  await someoneElse(copyId, "carpet");
  const title = page.locator("#knownDetails");
  await title.fill("");
  await freshPace(page);
  await title.pressSequentially("Synthetic", { delay: 20 });
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
  await page.waitForTimeout(200);
  await page.keyboard.type(" title two", { delay: 20 });
  same([(await title.inputValue()).trim(), (await dialog(page)).includes(CHANGED_ELSEWHERE)], ["Synthetic title two", true], "typing on under the message");
  // Tab goes to the message, and Escape closes nothing but the message.
  await page.keyboard.press("Tab");
  same(await page.evaluate(() => document.activeElement?.id), "saveAsNewQuoteButton", "Tab from the box to the message");
  await title.focus();
  await page.keyboard.press("Escape");
  same([await dialog(page), (await title.inputValue()).trim()], ["", "Synthetic title two"], "Escape while typing");

  // The quote is deleted meanwhile, so its Re box cannot open again.
  const gone = await newTab(page);
  await changes.modify(gone, quoteId, "basis");
  await gone.locator('#basisReviewSurface li[data-basis-key="tile"] .basis-line-tool').click();
  await gone.locator("#basisChatPrompt").fill("A darker tile, please");
  same((await run.api(page, "DELETE", "/api/quote-sessions/" + quoteId)).status, 200, "the quote was not deleted");
  await refresh(gone);
  check((await dialog(gone)).startsWith('Not saved: You were typing "A darker tile, please" in quote Ref'), "a Re message half typed on a deleted quote", await dialog(gone));
  await close(gone);

  // The same with a long link, which has no place to break: the message and its Close button stay on the screen, on a phone
  // too (row 108).
  const link = "https://example.test/" + "synthetic".repeat(32).slice(0, 279);
  const linked = await newTab(page);
  await changes.modify(linked, copyId, "basis");
  await openRe(linked, "tile");
  await linked.locator("#basisChatPrompt").fill(link);
  same((await run.api(page, "DELETE", "/api/quote-sessions/" + copyId)).status, 200, "the copy was not deleted");
  await refresh(linked);
  check((await dialog(linked)).includes(link), "a long link half typed on a deleted quote", await dialog(linked));
  for (const width of [1440, 375]) {
    await linked.setViewportSize({ width, height: 800 });
    const outside = await linked.evaluate(() => ["excelGeneratingTitle", "excelGeneratingMessage", "excelGeneratingCloseButton"].filter((id) => {
      const text = document.createRange();
      text.selectNodeContents(document.getElementById(id));
      const { left, right } = text.getBoundingClientRect();
      return left < 0 || right > innerWidth || !right;
    }));
    same(outside, [], `what lies off the screen at ${width} px`);
  }
  await linked.locator("#excelGeneratingCloseButton").click({ timeout: 5000 }).catch(() => check(false, "Close cannot be pressed on a phone"));
}

const openRe = (page, id) => page.locator(`#basisReviewSurface li[data-basis-key="${id}"] .basis-line-tool`).click();
const WORDS = "A darker tile, please";
// What the Re box shows, and the line it is for.
const reBox = (page) => page.evaluate(() => (elements.basisChatOverlay.hidden ? "closed" : [elements.basisChatPrompt.value, selectedBasisLine()?.id || "no line"]));

// "Quote not saved" opens while staff type in Re. Reopen and Save as a new quote put the words back on their line, found by
// the line itself and not by its place, or staff are told when it is gone; nothing is sent until they press Send (row 102).
async function reAfterARefusal() {
  const { page, quoteId } = await start();
  const asked = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs") asked.push(request.postDataJSON());
  });
  await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "sqm synthetic carpet tile - darker", tag: null, quantity: null, unit: null }));
  // Someone else saves first, and the refusal of this page's save arrives while staff type.
  const refusedWhileTyping = async (id, theirs, mine) => {
    await someoneElse(id, theirs);
    let release;
    const held = new Promise((resolve) => { release = resolve; });
    const hold = async (route) => { if (route.request().method() === "POST") await held; return route.fallback(); };
    await page.route(SAVE_ROUTE, hold);
    await untag(page, mine);
    await openRe(page, "tile");
    await page.locator("#basisChatPrompt").fill(WORDS);
    release();
    await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 15000 });
    check((await dialog(page)).includes(CHANGED_ELSEWHERE), "the save was not refused, so this checks nothing", await dialog(page));
    await page.unroute(SAVE_ROUTE, hold);
  };
  // The saved quote comes back without this line, as when someone else's analysis left it out.
  const answersWithout = (id, line) => page.route("**/api/quote-sessions/" + id, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const answer = await route.fetch();
    const body = await answer.json();
    const { draft_state: draft } = body.quote_session;
    draft.quoteBasisSections.forEach((section) => { section.lines = section.lines.filter((each) => each.id !== line); });
    draft.lineItems = draft.lineItems.filter((row) => row.source_basis_line_id !== line);
    // The page writes this text again from the lines.
    draft.quoteBasis = {};
    return route.fulfill({ response: answer, json: body });
  });
  const reopen = async () => {
    await page.locator("#reopenQuoteButton").click();
    await page.waitForFunction(() => !appIsBusy() && state.pricingDraftVersion !== false, null, { timeout: 15000 }).catch(async () => {
      check(false, "Reopen did not open the quote", [await dialog(page), await page.evaluate(() => [appIsBusy(), state.pricingDraftVersion, state.quoteSessionRestoreError])]);
    });
    await page.waitForTimeout(300);
  };
  const send = async (what) => {
    const before = asked.length;
    same(before, 0, "a message went out before Send: " + what);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => !elements.basisChatProposalActions.hidden || state.basisChat.completionNotice, null, { timeout: 60000 }).catch(() => {});
    const quote = await page.evaluate(() => state.quoteSessionId);
    same(asked.splice(0).map(({ payload, ...rest }) => (payload || rest)).map(({ basis_chat: chat, session_id: session }) => [chat?.question, chat?.line_index, session || quote]),
      [[WORDS, await page.evaluate(() => state.basisChat.lineIndex), quote]], "what Send sent: " + what);
    same(await page.evaluate(() => !elements.basisChatApplyButton.disabled && !elements.basisChatProposalActions.hidden), true, "the reply: " + what);
    await page.locator("#basisChatCloseButton").click();
  };

  // Its line stands one place further up in the saved quote.
  await refusedWhileTyping(quoteId, "carpet", "deck");
  await answersWithout(quoteId, "vinyl");
  await reopen();
  same([await dialog(page), await reBox(page), await page.evaluate(() => [state.activeSidePanel, state.basisChat.lineIndex])], ["", [WORDS, "tile"], ["basis", LINES.indexOf("tile") - 1]], "Reopen while typing in Re");
  await send("after Reopen");
  await page.unroute("**/api/quote-sessions/" + quoteId);

  // Its line is gone.
  await changes.toDashboard(page);
  await changes.modify(page, quoteId, "basis");
  await refusedWhileTyping(quoteId, "vinyl", "deck");
  await answersWithout(quoteId, "tile");
  await reopen();
  same([await dialog(page), await reBox(page)], [`Not saved: You were typing "${WORDS}" when this page was left, and it was not saved. Enter it again. Code: NEEDS_INPUT.`, "closed"], "Reopen without the line");
  if (await dialog(page)) await close(page);
  await page.unroute("**/api/quote-sessions/" + quoteId);
  // A box staff close opens empty, as before.
  await openRe(page, "edge");
  await page.locator("#basisChatPrompt").fill("Not this one");
  await page.locator("#basisChatCloseButton").click();
  await openRe(page, "edge");
  same(await reBox(page), ["", "edge"], "a box closed with its x");
  await page.locator("#basisChatCloseButton").click();

  await changes.toDashboard(page);
  await changes.modify(page, quoteId, "basis");
  await refusedWhileTyping(quoteId, "edge", "deck");
  // Refreshed before the new quote has opened, and before the page hears that its question was dropped: the words are the
  // new quote's by then.
  await page.evaluate(() => {
    const { fetch } = window;
    window.fetch = (url, options) => (!options?.method && /\/api\/quote-sessions\/quote-[^/]+$/.test(url) ? new Promise(() => {}) : fetch(url, options));
  });
  await page.locator("#saveAsNewQuoteButton").click();
  await page.waitForFunction((id) => state.quoteSessionId !== id && state.dashboardOperation?.type === "modify", quoteId, { timeout: 60000 });
  await refresh(page);
  same([await dialog(page), await reBox(page)], ["", [WORDS, "tile"]], "a refresh during Save as a new quote");
  await page.locator("#basisChatCloseButton").click({ timeout: 5000 }).catch(() => {});
  check(await page.evaluate((id) => state.quoteSessionId !== id, quoteId), "the refresh did not open the new quote");

  await changes.toDashboard(page);
  await changes.modify(page, quoteId, "basis");
  await refusedWhileTyping(quoteId, "tile", "deck");
  await page.locator("#saveAsNewQuoteButton").click();
  await page.waitForFunction((id) => state.quoteSessionId !== id && !appIsBusy() && !elements.excelGeneratingModal.hidden, quoteId, { timeout: 60000 });
  await page.waitForTimeout(300);
  check((await dialog(page)).startsWith("Saved as a new quote"), "Save as a new quote while typing in Re", await dialog(page));
  same(await page.evaluate(() => {
    const { x, y, width, height } = elements.excelGeneratingCloseButton.getBoundingClientRect();
    return [document.elementFromPoint(x + width / 2, y + height / 2)?.id, document.activeElement?.id];
  }), ["excelGeneratingCloseButton", "excelGeneratingCloseButton"], "the message is not in front of the Re box");
  await close(page);
  same(await reBox(page), [WORDS, "tile"], "the words in the new quote");
  await send("in the new quote");
}

// A tab closed with only a Re message half typed: Logout in another tab asks, and Modify quote brings the words back (row 103).
async function closedWithAReMessage() {
  const { page, quoteId } = await start();
  const typesAndCloses = async (each, undo) => {
    await openRe(each, "tile");
    await each.locator("#basisChatPrompt").fill(WORDS);
    await closeTabKeeping(each, undo);
  };
  await typesAndCloses(page);
  const logout = new LogoutPage(tab);
  const asked = await logout.press();
  check(logout.asks(asked, "Work in another tab is not saved and may be lost.",
    "Finish or save it in that tab first. If that tab is closed, press Modify quote on its quote in the Dashboard."), "Logout with a closed tab's Re message", asked);
  if (asked.signedOut) return;
  await logout.cancel();
  await changes.modify(tab, quoteId, "basis");
  await settled(tab);
  const NOT_SENT = `Not saved: You were typing "${WORDS}" when this page was left, and it was not saved. Enter it again. Code: NEEDS_INPUT.`;
  same([await dialog(tab), await reBox(tab)], [NOT_SENT, "closed"], "Modify with a closed tab's Re message");
  if (await dialog(tab)) await close(tab);

  // The quote was saved since: its newer version opens, and the words are still said.
  await typesAndCloses(tab);
  await someoneElse(quoteId, "deck");
  await changes.modify(tab, quoteId, "basis").catch(() => {});
  await heard(tab).then((said) => same(said, NOT_SENT, "Modify of a quote saved since"),
    () => check(false, "Modify of a quote saved since says nothing of the Re message"));
  same((await tags(tab)).deck, "Exclude", "the newer version");

  // The closed tab's last change arrived, though its answer did not: that is saved, and the words are not.
  const undo = await unheard(tab);
  await untag(tab, "vinyl");
  await heard(tab);
  await typesAndCloses(tab, undo);
  await changes.modify(tab, quoteId, "basis").catch(() => {});
  await heard(tab).then((said) => same(said, NOT_SENT, "Modify after a save without an answer"),
    () => check(false, "Modify after a save without an answer says nothing of the Re message"));
  same((await tags(tab)).vinyl, "Exclude", "the change without an answer");

  // Closed with its x, the box holds nothing: nobody is asked.
  await openRe(tab, "tile");
  await tab.locator("#basisChatPrompt").fill(WORDS);
  await tab.locator("#basisChatCloseButton").click();
  await closeTabKeeping(tab);
  const out = await new LogoutPage(tab).press();
  check(out.signedOut, "Logout names a Re message staff closed", out);
}

// The server never answers: each wait ends after a minute, says so and loses nothing, and a save goes on behind it (row 66).
// The page's own clock is moved on, so nobody waits that minute here.
async function noAnswer() {
  const { page, quoteId } = await start();
  await page.context().clock.install();
  await refresh(page);
  const covered = (what) => page.waitForFunction((title) => !elements.dashboardLoadingModal.hidden && (!title || elements.dashboardLoadingTitle.textContent === title), what, { timeout: 15000 });
  const uncovered = () => page.waitForFunction(() => elements.dashboardLoadingModal.hidden && !appIsBusy(), null, { timeout: 8000 }).then(() => true, () => false);
  const silent = [];
  const never = (route) => { silent.push(route.request().url()); };
  const only = (method, handler) => (route) => (route.request().method() === method ? handler(route) : route.fallback());
  // Nothing answers this address, for as long as during() takes.
  const unanswered = async (url, method, during, handler = never) => {
    const each = only(method, handler);
    await page.route(url, each);
    await during();
    await page.unroute(url, each);
  };
  // Most of the minute changes nothing; the rest of it ends the wait.
  const waitsAMinute = async (what) => {
    await page.waitForTimeout(700);
    await page.clock.fastForward(50000);
    await page.waitForTimeout(300);
    same(await page.evaluate(() => elements.dashboardLoadingModal.hidden), false, what + " ended too early");
    await page.clock.fastForward(11000);
    const ended = await uncovered();
    check(ended, what + " does not end");
    return ended;
  };
  const panel = () => page.evaluate(() => state.quoteSessionRestoreError);
  const INTERRUPTED = "The connection was interrupted. Check your internet connection, then try again.";
  const opening = "**/api/quote-sessions/" + quoteId;
  await changes.toDashboard(page);
  for (const [action, title] of [["modify-session", "Opening quote"], ["duplicate-session", "Duplicating quote"]]) {
    await unanswered(opening, "GET", async () => {
      await page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`).first().click();
      await page.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="${action}"]`).click();
      await covered(title);
      if (!await waitsAMinute(title)) return;
      check((await panel()).startsWith(INTERRUPTED) && (await page.locator("#dashboardSelectedSessionPanel").innerText()).includes(INTERRUPTED), "what is said: " + title, await panel());
      same(await page.evaluate(() => state.activeAppView), "dashboard", "where the page is: " + title);
    });
    if (wrong.length) await refresh(page);
  }

  // A large answer still arriving after the minute is read whole.
  const slow = await new SlowAnswer(run.server.baseUrl).start();
  try {
    await unanswered(opening, "GET", async () => {
      const begun = page.waitForResponse((response) => response.url().endsWith(quoteId) && response.request().method() === "GET", { timeout: 15000 });
      await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="modify-session"]').click();
      same((await begun).status(), 200, "the slow answer");
      await page.waitForTimeout(700);
      await page.clock.fastForward(61000);
      await page.waitForTimeout(500);
      slow.sendRest();
      check(await uncovered(), "a slow answer does not open the quote");
      same(await page.evaluate(() => [state.activeAppView, state.quoteSessionId, state.quoteSessionRestoreError]), ["quote", quoteId, ""], "an answer still arriving after the minute");
    }, slow.route);
  } finally {
    slow.close();
  }
  if (await page.evaluate(() => state.activeAppView) !== "quote") await changes.modify(page, quoteId, "basis");
  await run.openPanel(page, "basis");
  await changes.idle(page);

  // Back to Dashboard during a save: the quote stays, says so, and the save still lands once the server goes on.
  let release;
  const goesOn = new Promise((resolve) => { release = resolve; });
  await unanswered(SAVE_ROUTE, "POST", async () => {
    await untag(page, "deck");
    await page.locator("#backToDashboardButton").click();
    await covered("Opening dashboard");
    if (await waitsAMinute("Back to Dashboard")) {
      check((await dialog(page)).startsWith("Quote not saved: The connection was interrupted, so this page cannot tell whether your last change was saved. Please try again."), "Back during a save without an answer", await dialog(page));
      same([await page.evaluate(() => state.activeAppView), (await tags(page)).deck, (await saved(quoteId)).deck[0]], ["quote", "Exclude", "Include"], "the change after Back");
      await close(page);
    }
    release();
    await reaches(quoteId, "deck", "Exclude", "a save that was waited for no longer did not arrive");
  }, async (route) => { await goesOn; return route.continue(); });
  await changes.idle(page);
  await changes.toDashboard(page);
  same(await dialog(page), "", "Back once the save has arrived");
  await changes.modify(page, quoteId, "basis");

  // The page's own start. What this browser keeps of the quote is not touched.
  const kept = () => page.evaluate(() => { const { savedAt: _when, draftFingerprint: _asLeft, ...copy } = JSON.parse(localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY))); return copy; });
  const changed = (was, is) => [...new Set([...Object.keys(was), ...Object.keys(is)])].filter((key) => JSON.stringify(was[key]) !== JSON.stringify(is[key])).map((key) => [key, JSON.stringify(was[key])?.slice(0, 80), JSON.stringify(is[key])?.slice(0, 80)]);
  const starts = async () => { await page.reload({ waitUntil: "commit" }); await page.waitForFunction(() => typeof state !== "undefined" && typeof elements !== "undefined" && state.isBooting, null, { timeout: 15000 }); };
  await untag(page, "tile");
  await changes.idle(page);
  const before = await kept();
  await unanswered("**/api/profiles", "GET", async () => {
    await starts();
    await page.waitForTimeout(1500);
    for (let limits = 0; limits < 2; limits += 1) {
      await page.clock.fastForward(61000);
      await page.waitForTimeout(700);
    }
    const said = await page.evaluate(() => [elements.dashboardLoadingTitle.textContent, elements.dashboardLoadingMessage.textContent]);
    same(said, ["Workspace unavailable", "Pricing references could not be loaded. Refresh this page to try again. Your saved quote has not been changed. Code: PRICING_REFERENCE_UNAVAILABLE."], "a start without the pricing references");
    same(changed(before, await kept()), [], "what changed in the browser's copy after such a start");
  });
  await unanswered("**/api/session", "GET", async () => {
    await starts();
    await waitsAMinute("a start without an answer who is signed in");
    const said = await page.evaluate(() => (stepMessagePopup.isOpen() ? stepMessagePopup.text : ""));
    check(said.startsWith(INTERRUPTED), "what is said of a start without an answer", said);
    same(changed(before, await kept()), [], "what changed in the browser's copy after a start without an answer");
  });
  await refresh(page);
  same([await page.evaluate(() => state.quoteSessionId), (await tags(page)).tile], [quoteId, "Exclude"], "the quote after the server answers again");
  check(silent.length >= 4, "the silent server was not asked, so this checks nothing", silent);

  // A slow job runs until it is done: Confirm, and a delete on the Dashboard, have no limit.
  const answeredLate = async (what, url, method, press, busy) => {
    let reached, goOn;
    const asked = new Promise((resolve) => { reached = resolve; });
    const answer = new Promise((resolve) => { goOn = resolve; });
    await unanswered(url, method, async () => {
      await press();
      await asked;
      for (let minutes = 0; minutes < 12; minutes += 4) {
        await page.clock.fastForward(4 * 60000);
        await page.waitForTimeout(200);
      }
      check(await page.evaluate(busy), what + " is given up after some minutes");
      goOn();
      await page.waitForFunction(() => !appIsBusy() && !state.quoteSessionDeleteBusy, null, { timeout: 15000 });
    }, async (route) => { reached(); await answer; return route.continue().catch(() => {}); });
    await changes.idle(page);
  };
  await run.openPanel(page, "basis");
  await answeredLate("Confirm", /\/api\/(line-items\/normalize|quote-sessions\/pricing-selections)$/, "POST", () => run.confirm(page, { goOn: false }), () => appIsBusy());
  const included = LINES.filter((id) => !["deck", "tile"].includes(id));
  const priced = (await output(page)).filter(([id]) => included.includes(id));
  same([await page.evaluate(() => state.activeSidePanel === "basis"), priced.length, priced.every((row) => row[6] > 0), await dialog(page)], [false, included.length, true, ""], "Confirm answered after 12 minutes");
  await changes.toDashboard(page);
  await page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`).first().click();
  await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="delete-session"]').click();
  await answeredLate("a delete on the Dashboard", opening, "DELETE", () => page.locator("#confirmQuoteSessionDeleteButton").click(), () => state.quoteSessionDeleteBusy);
  same(await page.evaluate((id) => [elements.quoteSessionDeleteError.hidden, state.quoteSessions.some((entry) => entry.session_id === id)], quoteId), [true, false], "a delete answered after 12 minutes");
}

const parts = { nothingNew, typingOn, reAfterARefusal, closedWithAReMessage, noAnswer, refreshing, typing, closing, backAndForward, someoneElseSaves, closedAndSaved, deleted, later, offlineAndHidden, confirming, excel, copies };
const part = process.argv[2] || "refreshing";
try {
  assert(parts[part], "unknown part", part);
  await parts[part]();
  assert(!wrong.length, `${wrong.length} faults in ${part}`, wrong);
  run.finish({ part, saves: run.saves.totals() });
} catch (error) {
  if (wrong.length) console.error(JSON.stringify(wrong, null, 1));
  run.fail(error);
} finally {
  await run.close();
}
