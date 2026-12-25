// Refreshing, closing and leaving the page (#209 rows 29 and 34), in the real UI in a real browser: what staff changed is
// there afterwards, or they are told, and nobody reads of another tab's change when there was none. Someone else's change is
// still found. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { SavedChanges } from "./lib/saved-changes.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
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

// This page's saves never leave it. A browser sends the last save of a closing page past every test hook, so it is done here.
const cutOff = (page) => page.evaluate(() => {
  const real = window.fetch;
  window.fetch = (url, options) => (options?.method === "POST" && String(url).includes("/api/quote-sessions") ? Promise.reject(new TypeError("Synthetic: cut off")) : real(url, options));
});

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
  const title = page.locator("#projectTitleEditor");
  const onServer = async () => (await run.record(quoteId)).customer_summary.project_name;
  await run.openPanel(page, "customer");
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
  same([await dialog(page), await title.innerText(), await onServer()], ["", "Synthetic title one", "Synthetic title one"], "the old words put back and a refresh after a lost answer");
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
  await cutOff(page);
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
  await cutOff(next);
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
  check(next.asks(asked, "Work in another tab is not saved and will be lost.",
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
  await page.context().setOffline(true);
  await untag(page, "carpet");
  await heard(page);
  const other = watchErrors(await run.signedInPage({ address: "192.0.2.60" }));
  const gone = await run.api(other, "DELETE", "/api/quote-sessions/" + quoteId);
  check(gone.status === 200, "the quote was not deleted", gone);
  await page.context().setOffline(false);
  await refresh(page);
  const said = await dialog(page);
  check(said.startsWith("Quote not saved: This quote is no longer in the Dashboard: it was deleted, or you can no longer open it. Your work is still on this page. Save as a new quote to keep it. Code: NOT_FOUND."),
    "a refresh of a deleted quote", said);
  same(await page.locator("#reopenQuoteButton").isVisible(), false, "Reopen is offered for a deleted quote");
  await refresh(page);
  check((await dialog(page)).includes("no longer in the Dashboard"), "a second refresh of a deleted quote", await dialog(page));

  // Closed instead: Logout in another tab does not point to a quote that is not there, and a day later the copy goes.
  const spare = await newTab(page);
  const closedId = await tabId(page);
  await page.goto("about:blank");
  const logout = new LogoutPage(spare);
  const asked = await logout.press();
  check(logout.asks(asked, "Work in another tab is not saved and will be lost.", "Finish or save it in that tab first."), "Logout with the copy of a deleted quote", asked);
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

  await untag(page, "deck");
  await cutOff(page);
  await closeTab(page);
  await run.api(other, "DELETE", "/api/quote-sessions/" + copy);
  const age = (target, id, days) => target.evaluate(([tabKey, away]) => localStorage.setItem("swooshz_tab_seen_v1:" + tabKey, String(Date.now() - away * 86400000)), [id, days]);
  check((await tabRecords(spare)).some(([, id]) => id === closedId), "the closed tab's copy was not there to begin with");
  await age(spare, closedId, 3);
  await refresh(spare);
  await spare.waitForTimeout(1500);
  same((await tabRecords(spare)).filter(([, id]) => id === closedId), [], "the copy of a deleted quote is kept for ever");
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
  await tab.evaluate((id) => localStorage.setItem("swooshz_tab_seen_v1:" + id, String(Date.now() - 3 * 86400000)), closedId);
  await refresh(tab);
  await tab.waitForTimeout(1000);
  await changes.toDashboard(tab);
  await changes.modify(tab, quoteId, "basis");
  await settled(tab);
  same([await dialog(tab), (await saved(quoteId)).tile[0]], ["", "Exclude"], "a change of a tab closed for three days");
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
  const visibility = (value) => page.evaluate((shown) => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => shown });
    document.dispatchEvent(new Event("visibilitychange"));
  }, value);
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
  await run.confirm(page);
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
  await run.confirm(page);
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
  // The page saves the quote first; then the run saves it once more.
  let was = "";
  const ranUnheard = async (what) => {
    for (let tries = 0; tries < 120 && (!was || await revision() === was); tries += 1) await page.waitForTimeout(250);
    check(was && await revision() !== was, what + " did not save the quote, so this checks nothing");
  };
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await page.context().route(/\/api\/jobs$/, async (route) => { was = await revision(); await route.fetch(); await held; return route.abort().catch(() => {}); }, { times: 1 });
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
  was = "";
  await page.context().route(/\/api\/jobs(\/|$)/, async (route) => {
    if (route.request().method() === "GET") return route.fulfill({ status: 404, json: { error: "Not found" } });
    was = was || await revision();
    await route.fetch();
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
}

const parts = { refreshing, typing, closing, backAndForward, someoneElseSaves, closedAndSaved, deleted, later, offlineAndHidden, confirming, excel, copies };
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
