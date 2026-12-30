// What the screens must do at every width staff use (#443 row 20; release line LF-01): no words run under the button
// beside them. And for someone at the keyboard (rows 17, 21, 25 and 38; release line LF-02): no key pressed
// while a window is open acts on what it covers, the page or another window (Escape too), and Tab stays inside that window and comes back to its first control,
// for every window the page has; and a quote card, a quantity, a possible match and the Dashboard's Duplicate Quote and
// delete buttons show the app's teal outline when Tab reaches them, never for the mouse. Synthetic data, no paid AI.
// Run some cases: node scripts/playwright-screen-standards.mjs --only=keys
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const run = new SyntheticQuoteRun("screen-standards");
const only = process.argv.find((arg) => arg.startsWith("--only="))?.slice(7).split(",");
const result = { cases: {} };
const DRAFT = cannedDraft([
  { id: "cabinet", section: "Synthetic Rentals", text: "nos. synthetic storage cabinet", quantity: 3, unit: "nos", keyword: "synthetic-rentals-synthetic-storage-cabinet" },
  { id: "stool", section: "Synthetic Rentals", text: "nos. synthetic stool", quantity: 2, unit: "nos" },
  { id: "mural", section: "Bespoke Works", text: "Hand painted mural", quantity: 2, unit: "nos" },
], { profile: "6m x 6m booth footprint, corner" });

let page, flow;
const toDashboard = async () => {
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
};
// The one quote made as staff make it, once a case needs it; the page is then on the Dashboard.
let made = null;
const quote = () => (made ||= (async () => {
  await run.buildToBasis(page, { knownDetails: "Booth is 6m x 6m" });
  await flow.idle();
  const id = await flow.quoteId();
  await toDashboard();
  return id;
})());
// Copies of it, so that more than one quote can be ticked and Enter can open each of them.
let copied = null;
const copies = () => (copied ||= (async () => {
  const { customer_summary, quote_company_profile, pricing_reference, commercials, draft_state } = (await run.api(page, "GET", "/api/quote-sessions/" + await quote())).body.quote_session;
  for (const name of ["one", "two", "three"]) {
    const saved = await run.api(page, "POST", "/api/quote-sessions", {
      customer_summary, quote_company_profile, pricing_reference, commercials, draft_state: { ...draft_state, images: [], headerLogo: null },
      session_id: `quote-keys-${name}`, status: {}, expected_draft_version: "",
    });
    assert(saved.status === 200, "a synthetic quote was not saved", saved);
  }
  await page.evaluate(() => loadQuoteDashboard());
})());
const reopen = async (step) => {
  await run.openDashboardQuote(page, await quote());
  await run.openPanel(page, step);
  await flow.idle();
};

const focused = () => page.evaluate(() => {
  const { id, className } = document.activeElement;
  return { id: id || String(className), window: document.activeElement.closest('[aria-modal="true"]')?.id || "" };
});
const TEAL = (offset) => ["solid", "2px", "rgb(15, 118, 110)", offset];
const outline = (selector) => page.locator(selector).first().evaluate(async (element) => {
  await Promise.all(element.getAnimations().map((change) => change.finished)); // the style moves over a moment
  const { outlineStyle, outlineWidth, outlineColor, outlineOffset } = getComputedStyle(element);
  return [outlineStyle, outlineWidth, outlineColor, outlineOffset];
});
// Reached by Tab from the control before it, as staff do; then pressed on with the mouse, which must show no outline.
const checkOutline = async (selector, offset) => {
  const target = page.locator(selector).first();
  await target.scrollIntoViewIfNeeded();
  await target.focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  assert(await target.evaluate((element) => element === document.activeElement), selector + " is not a Tab stop", await focused());
  same(await outline(selector), TEAL(offset), selector + " does not show the outline by keyboard");
  await page.evaluate(() => document.activeElement.blur());
  await target.hover();
  await page.mouse.down();
  const pressed = (await outline(selector))[0];
  await page.mouse.move(0, 0); // let go elsewhere, so that the button is not pressed; on the Dashboard that clears the selection
  await page.mouse.up();
  same(pressed, "none", selector + " shows the outline for the mouse");
};
const windows = () => page.evaluate(() => [...document.querySelectorAll('[aria-modal="true"]')].filter((box) => !box.hidden && box.getClientRects().length).map((box) => box.id));
const openSettings = async () => {
  await page.locator("#settingsButton").click();
  await page.waitForFunction(() => state.pendingPricingReference?.items?.length && !pricingReferenceOperationBusy(), null, { timeout: 30000 });
};

// Each case starts and ends on the Dashboard.
const cases = {
  // One quote is selected on the Dashboard while a window is open. Whatever has the focus (a control of the window,
  // nothing, or a control the window covers), the Dashboard's keys do nothing until it closes.
  async keys() {
    await copies();
    const deletes = [];
    page.on("request", (request) => { if (request.method() === "DELETE") deletes.push(request.url()); });
    const CARD = '#dashboardSessionsList [data-quote-session-id="quote-keys-two"]';
    await page.locator(CARD).click();
    const shown = async () => ({ view: await page.evaluate(() => state.activeAppView), selected: await page.evaluate(() => [...new Set([...dashboardSelectedSessionIds(), state.dashboardActiveSessionId].filter(Boolean))]), windows: await windows(), deletes: deletes.length });
    const start = await shown();
    same([start.view, start.selected, start.windows], ["dashboard", ["quote-keys-two"], []], "the case does not start with one selected quote and no window");

    // The way it was found: Settings open, the focus on one of its tabs, Delete and then Enter.
    await openSettings();
    await page.locator("#pricingReferenceManageTab").focus();
    await page.keyboard.press("Delete");
    await page.waitForTimeout(100); // the question takes the focus a moment later
    same(await windows(), ["pricingReferenceModal"], "Delete in Settings asked to delete the quote behind it");
    await page.keyboard.press("Enter");
    await page.waitForTimeout(100);
    same(await shown(), { ...start, windows: ["pricingReferenceModal"] }, "Delete then Enter in Settings acted on the Dashboard");
    await page.locator("#pricingReferenceCloseButton").click();

    // Every window the page has, also one added later. A covered control is one that acts at once when it is pressed.
    const all = await page.evaluate(() => [...document.querySelectorAll('[aria-modal="true"]')].map((box) => box.id));
    const acted = [];
    for (const id of all) {
      await page.evaluate((name) => { document.getElementById(name).hidden = false; }, id);
      const open = { ...start, windows: [id] };
      for (const focus of ["", CARD, '[data-dashboard-panel-action="delete-session"]', "#dashboardSelectModeButton"]) {
        for (const key of ["Delete", "ArrowDown", "ArrowUp", " ", "Control+ ", "Enter"]) {
          await page.evaluate((selector) => { document.activeElement?.blur?.(); if (selector) document.querySelector(selector).focus(); }, focus);
          await page.keyboard.press(key);
          const now = await shown();
          if (JSON.stringify(now) === JSON.stringify(open)) continue;
          acted.push(`${key} with ${focus || "nothing"} focused behind ${id}`);
          // Back to one selected quote under this one window.
          await page.evaluate(([name, card]) => {
            for (const box of document.querySelectorAll('[aria-modal="true"]')) box.hidden = box.id !== name;
            state.quoteSessionDeletePendingIds = [];
            if (state.activeAppView !== "dashboard") showDashboard();
            setDashboardSelection(card, { mode: "clear" });
            setDashboardSelection(card, { mode: "single" });
          }, [id, "quote-keys-two"]);
        }
      }
      await page.evaluate((name) => { document.getElementById(name).hidden = true; }, id);
    }
    assert(!acted.length, `${acted.length} keys acted on the page behind a window`, acted.slice(0, 40));

    // What's new covers the page too.
    await page.locator("#whatsNewButton").click();
    await page.locator("#whatsNewTitle").click();
    for (const key of ["Delete", "ArrowDown", "Enter"]) await page.keyboard.press(key);
    same(await shown(), start, "a key pressed in What's new acted on the Dashboard");
    await page.keyboard.press("Escape");

    // With no window open the same keys work: move, ask to delete, take the question back, open.
    await page.evaluate(() => document.activeElement?.blur?.());
    await page.keyboard.press("ArrowDown");
    const [moved] = (await shown()).selected;
    assert(moved && moved !== "quote-keys-two", "ArrowDown does not move on the Dashboard once the windows are closed", moved);
    await page.keyboard.press("Delete");
    same(await windows(), ["quoteSessionDeleteModal"], "Delete does not ask on the Dashboard once the windows are closed");
    await page.keyboard.press("Escape");
    // Escape with a covered control focused closes the window.
    await page.keyboard.press("Delete");
    await page.waitForFunction(() => document.activeElement?.id === "confirmQuoteSessionDeleteButton", null, { timeout: 5000 });
    await page.locator(CARD).focus();
    await page.keyboard.press("Escape");
    same([await windows(), deletes], [[], []], "Escape does not close the delete question while a card behind it has the focus");
    await page.evaluate(() => document.activeElement?.blur?.());
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => state.activeAppView === "quote" && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 15000 });
    await toDashboard();
    return { windows: all.length };
  },

  // Tab goes round the open window both ways and stops at each control once; the page behind it is never reached.
  async windows() {
    const round = async (name, key) => {
      const stops = await page.locator(`#${name}`).evaluate((box) => [...box.querySelectorAll("a[href], button, input, select, textarea")]
        .filter((control) => !control.disabled && control.tabIndex >= 0 && control.getClientRects().length).length);
      const seen = [];
      for (let press = 0; press < stops; press += 1) {
        await page.keyboard.press(key);
        const at = await focused();
        assert(at.window === name, `${key} left ${name}`, { seen, at });
        seen.push(at.id);
      }
      assert(new Set(seen).size === stops, `${key} does not stop at every control of ${name} once`, { seen, stops });
      return seen;
    };
    await openSettings();
    const settings = await round("pricingReferenceModal", "Tab");
    assert(["pricingReferenceCloseButton", "settingsPricingTab", "pricingReferenceManageTab", "pricingReferenceImportTab"].every((control) => settings.includes(control)),
      "Tab does not come back to the X and the tabs of Settings", settings);
    await round("pricingReferenceModal", "Shift+Tab");
    // A click on plain text takes the focus away but keeps the place: Tab goes on from there, not from the X.
    await page.locator("#pricingReferenceModalTitle").click();
    await page.keyboard.press("Tab");
    same((await focused()).id, "pricingReferenceCloseButton", "Tab after a click on the title does not go to the control after it");
    await page.locator("#pricingReferenceModalTitle").click();
    await page.keyboard.press("Shift+Tab");
    same((await focused()).id, "pricingReferenceCancelButton", "Shift+Tab from the title does not go to the last control of Settings");

    // The rows open over Settings: Tab stays in the window in front, and goes on from a row whose text was clicked.
    await page.locator("#pricingReferenceManageStatus [data-pricing-reference-table-open]").click();
    await page.locator("#pricingReferenceTableCloseButton").focus();
    await page.keyboard.press("Shift+Tab");
    assert((await focused()).window === "pricingReferenceTableOverlay", "Tab left the rows for the window behind them", await focused());
    const row = page.locator("#pricingReferenceTableOverlay tbody tr").nth(2);
    await row.locator("td").nth(6).click({ position: { x: 4, y: 4 } });
    const before = await row.evaluate((node) => [...document.querySelectorAll("#pricingReferenceTableOverlay tbody tr")].indexOf(node));
    await page.keyboard.press("Tab");
    const after = await page.evaluate(() => [...document.querySelectorAll("#pricingReferenceTableOverlay tbody tr")].indexOf(document.activeElement.closest("tr")));
    assert(after === before || after === before + 1, "Tab after a click on a row's text does not go on from that row", { before, after, at: await focused() });
    await page.locator("#pricingReferenceTableCloseButton").click();

    // An empty file is refused in a message over the window: its X is the stop after the window's last control.
    await page.locator("#pricingReferenceImportTab").click();
    await page.locator("#pricingReferenceFile").setInputFiles({ name: "empty.csv", mimeType: "text/csv", buffer: Buffer.from("") });
    await page.locator("#stepMessagePopup.is-error").waitFor({ state: "visible", timeout: 10000 });
    await page.locator("#pricingReferenceCloseButton").focus();
    await page.keyboard.press("Shift+Tab");
    same((await focused()).id, "stepMessagePopupClose", "the X of a message over the window cannot be reached");
    await page.keyboard.press("Enter");
    await page.keyboard.press("Tab");
    same((await focused()).id, "pricingReferenceCloseButton", "Tab does not go back into the window once the message is closed");
    await page.locator("#pricingReferenceCloseButton").click();

    // Every window the page has: Tab from a control it covers goes into it and never comes out, both ways.
    const left = [];
    for (const id of await page.evaluate(() => [...document.querySelectorAll('[aria-modal="true"]')].map((box) => box.id))) {
      await page.evaluate((name) => { document.getElementById(name).hidden = false; }, id);
      const stops = await page.evaluate((name) => WindowKeys.stops(document.getElementById(name)).length, id);
      for (const key of ["Tab", "Shift+Tab"]) {
        await page.locator("#newQuoteButton").focus();
        for (let press = 0; press < Math.min(stops, 12) + 1; press += 1) {
          await page.keyboard.press(key);
          const at = await focused();
          // A window with nothing to press (a spinner) keeps the focus where it was.
          if (at.window !== id && !(stops === 0 && at.id === "newQuoteButton")) { left.push(`${key} ${press + 1} in ${id} went to ${at.id}`); break; }
        }
      }
      await page.evaluate((name) => { document.getElementById(name).hidden = true; }, id);
    }
    assert(!left.length, "Tab left a window", left);

    await reopen("basis");
    await page.locator("#resetQuoteBasisButton").focus();
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.activeElement.id === "cancelResetDraftButton", null, { timeout: 5000 });
    same([await round("resetDraftConfirmModal", "Tab"), await round("resetDraftConfirmModal", "Shift+Tab")],
      [["confirmResetDraftButton", "cancelResetDraftButton"], ["confirmResetDraftButton", "cancelResetDraftButton"]], "Tab does not go between Cancel and Reset Draft");
    await page.keyboard.press("Escape");
    // Without a window Tab goes on through the page.
    await page.locator("#resetQuoteBasisButton").focus();
    await page.keyboard.press("Tab");
    assert((await focused()).id !== "resetQuoteBasisButton", "Tab stands still with no window open", await focused());
    await toDashboard();
    return { settings: settings.length };
  },

  // Escape with one window over another: it does to the one in front what it does when that one is open alone, and nothing
  // to the one it covers.
  async escape() {
    await reopen("basis");
    // As staff do it: a message typed in Re, Settings opened over it with the mouse, Escape.
    const words = "Taller, 2.4 m, and in white";
    await page.locator('#basisReviewSurface li[data-basis-key="cabinet"] .basis-line-tool').click();
    await page.locator("#basisChatPrompt").fill(words);
    await openSettings();
    same(await windows(), ["basisChatOverlay", "pricingReferenceModal"], "Settings does not open over Re");
    await page.keyboard.press("Escape");
    same([await windows(), await page.locator("#basisChatPrompt").inputValue()], [["basisChatOverlay"], words], "Escape in Settings closed Re behind it or lost its message");
    await page.keyboard.press("Escape");
    same(await windows(), [], "Escape does not close Re once it is the window in front");

    // Every window the page has, also one added later, alone and then two at a time. The window in front is the one the
    // mouse meets in the middle of the page.
    const all = await page.evaluate(() => [...document.querySelectorAll('[aria-modal="true"]')].map((box) => box.id));
    const escape = async (open) => {
      const front = await page.evaluate((names) => {
        document.activeElement?.blur?.();
        for (const box of document.querySelectorAll('[aria-modal="true"]')) box.hidden = !names.includes(box.id);
        return document.elementFromPoint(innerWidth / 2, innerHeight / 2).closest('[aria-modal="true"]')?.id;
      }, open);
      assert(open.includes(front), "no window lies in the middle of the page", { open, front });
      await page.keyboard.press("Escape");
      return { front, left: await windows() };
    };
    const stays = [];
    for (const name of all) if ((await escape([name])).left.length) stays.push(name);
    // Nothing to close: the two spinners (a finished "Excel ready" does close), and Feedback, which has its own X.
    same(stays, ["excelGeneratingModal", "dashboardLoadingModal", "feedbackModal"], "Escape alone no longer closes the windows it should");
    const wrong = [];
    for (const [at, one] of all.entries()) {
      for (const other of all.slice(at + 1)) {
        const { front, left } = await escape([one, other]);
        const right = [one, other].filter((name) => name !== front || stays.includes(name));
        if (JSON.stringify(left) !== JSON.stringify(right)) wrong.push(`${front} over ${front === one ? other : one} left ${left.join(" and ") || "none"}`);
      }
    }
    await page.evaluate(() => { for (const box of document.querySelectorAll('[aria-modal="true"]')) box.hidden = true; });
    assert(!wrong.length, `Escape did not act on the window in front for ${wrong.length} pairs`, wrong);
    await toDashboard();
    return { windows: all.length };
  },

  // The outline is drawn just inside the card: the list cuts off what is outside it (owner, INT-SQAG-202612250003).
  async cards() {
    await quote();
    await checkOutline(".dashboard-session-card", "-2px");
    return {};
  },

  // The other five the owner named (INT-SQAG-202612270017).
  async places() {
    await copies();
    await reopen("basis");
    await checkOutline(".basis-quantity-edit", "2px");
    await checkOutline(".basis-line-possible-match", "2px");
    await toDashboard();
    await page.locator(".dashboard-session-card").first().click();
    await checkOutline('[data-dashboard-panel-action="duplicate-session"]', "2px");
    await checkOutline('[data-dashboard-panel-action="delete-session"]', "2px");
    await page.locator("#dashboardSelectModeButton").click(); // Select
    await page.locator("#dashboardSelectModeButton").click(); // Select all visible
    await checkOutline('[data-dashboard-panel-action="delete-selected"]', "2px");
    return {};
  },

  // "Price to be discussed" is longer than any amount: in the table it takes two lines clear of Del, also at 881 px, the
  // narrowest page that shows a table (below it each row is a card), and amounts keep one line.
  async amounts() {
    await reopen("basis");
    await run.tickOpenLines(page);
    for (const line of ["stool", "mural"]) await flow.decideLine(line, "Include");
    await flow.confirmPricing();
    const shown = {};
    for (const [width, height] of [[881, 800], [1024, 768], [1280, 800], [1440, 900], [1920, 1080], [375, 812]]) {
      await page.setViewportSize({ width, height });
      shown[width] = await page.evaluate(() => [...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")].map((row) => {
        const cell = row.querySelector(".amount-cell"), button = row.querySelector(".output-delete-button").getBoundingClientRect();
        const range = document.createRange();
        range.selectNodeContents(cell);
        const words = range.getBoundingClientRect();
        const beside = words.top < button.bottom && button.top < words.bottom;
        return { text: cell.innerText.trim(), gap: beside ? Math.round(button.left - words.right) : null, lines: range.getClientRects().length };
      }));
      assert(shown[width].some(({ text }) => text === "Price to be discussed"), "the quote has no line to price later", shown[width]);
      assert(shown[width].every(({ gap }) => gap === null || gap >= 0), `words run under Del at ${width} px`, shown[width]);
      assert(shown[width].every(({ text, lines }) => lines === 1 || (text === "Price to be discussed" && (width < 881 || lines === 2))), `an amount is broken over lines at ${width} px`, shown[width]);
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await toDashboard();
    return { shown };
  },

  // "Quote not saved" opens over a box staff type in and leaves them in it: letters still go into the box, but Enter
  // sends nothing while the message covers it.
  async typing() {
    await reopen("basis");
    await page.locator('#basisReviewSurface li[data-basis-key="cabinet"] .basis-line-tool').click();
    await page.locator("#basisChatPrompt").fill("Taller, ");
    const jobs = [];
    const count = (request) => { if (request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs") jobs.push(request.url()); };
    page.on("request", count);
    await page.evaluate(() => showQuoteNotSavedModal("Synthetic refusal."));
    await page.keyboard.type("please");
    await page.keyboard.press("Enter");
    await page.waitForTimeout(300);
    same([await page.locator("#basisChatPrompt").inputValue(), jobs, await page.locator("#excelGeneratingModal").isVisible()], ["Taller, please", [], true],
      "typing on under a message lost letters or sent the Re message");
    await page.keyboard.press("Escape");
    page.off("request", count);
    await page.locator("#basisChatPrompt").fill("");
    await page.locator("#basisChatCloseButton").click();
    await toDashboard();
    return {};
  },

  // A copy opens by itself. Keys pressed while it is made, also with a control behind the loading window focused, and right
  // after it opened do nothing to the quotes of the Dashboard, and the focus does not stay on a control that is gone.
  async copying() {
    await copies(); // so that a key can go to another quote
    const source = await quote(), quotes = await page.evaluate(() => state.quoteSessions.length);
    const CARD = `#dashboardSessionsList [data-quote-session-id="${source}"]`, OTHER = '#dashboardSessionsList [data-quote-session-id="quote-keys-two"]', DUPLICATE = '[data-dashboard-panel-action="duplicate-session"]';
    const shown = () => page.evaluate(() => ({ view: state.activeAppView, active: state.dashboardActiveSessionId, ticked: dashboardSelectedSessionIds(), windows: [...document.querySelectorAll('[aria-modal="true"]')].filter((box) => !box.hidden).map((box) => box.id),
      gone: document.activeElement !== document.body && !document.activeElement.getClientRects().length }));
    const press = async (focus, start, when) => {
      for (const key of ["Delete", "ArrowDown", "ArrowUp", " ", "Enter", "Escape"]) {
        await page.evaluate((selector) => { document.activeElement?.blur?.(); if (selector) document.querySelector(selector).focus(); }, focus);
        await page.keyboard.press(key);
        same(await shown(), start, `${key} with ${focus || "nothing"} focused acted on the Dashboard ${when}`);
      }
    };
    let release;
    const held = new Promise((resolve) => { release = resolve; });
    const hold = async (route) => { await held; await route.fallback(); };
    await page.route(`**/api/quote-sessions/${source}`, hold);
    await page.locator(CARD).click();
    await page.locator(DUPLICATE).focus();
    await page.keyboard.press("Enter");
    await page.locator("#dashboardLoadingModal").waitFor({ state: "visible", timeout: 5000 });
    try {
      const making = await shown();
      same([making.view, making.active, making.windows], ["dashboard", source, ["dashboardLoadingModal"]], "the loading window does not cover the Dashboard");
      for (const focus of ["", OTHER]) await press(focus, making, "while a copy is made");
      await page.locator(OTHER).focus();
    } finally {
      release();
      await page.waitForFunction(() => !appIsBusy() && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
      await page.unroute(`**/api/quote-sessions/${source}`, hold);
    }
    const open = await shown();
    assert(open.view === "quote" && open.active !== source && !open.windows.length && !open.gone, "the copy did not open by itself, or the focus stayed on a control that is gone", open);
    await press("", open, "behind the copy that opened");
    await toDashboard();
    same(await page.evaluate(() => state.quoteSessions.length), quotes + 1, "the keys made or deleted a quote");
    return {};
  },
};

try {
  await run.start(DRAFT);
  page = await run.signedInPage();
  flow = new QuoteFlow(run, page);
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
  const failures = [];
  for (const [name, check] of Object.entries(cases)) {
    if (only && !only.includes(name)) continue;
    // Every case runs, so one failure does not hide another; the next one starts on a fresh Dashboard.
    try { result.cases[name] = { status: "PASS", ...await check() }; } catch (error) {
      failures.push(`${name}: ${error.message}`);
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.evaluate(() => { localStorage.clear(); sessionStorage.clear(); });
      await page.reload();
      await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
      if (await page.evaluate(() => state.activeAppView !== "dashboard")) await toDashboard();
    }
  }
  assert(!failures.length, `${failures.length} of the screen checks failed:\n${failures.join("\n")}`);
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
