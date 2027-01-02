// What's new in the top bar (#198): the bell, its New dot and the panel of folds, as staff see them in the internal
// password mode live runs. The notes come from a route stub with synthetic text, plus one walk through the real
// /api/whats-new. B1 to B3: first visit, a newer update, Older updates. B4 to B6: no notes, a failed read, note text that
// looks like markup. B7: keyboard and click-outside closing. B8: the top bar at six widths and at every width from 300 to
// 1340 px in both views. B9: blocked storage. B10: notes still loading, on first load and on retry. B11: a read that is
// never answered. B12: places and changes open and close. B13: an older update is read when it is pressed. B14: sizes,
// scrolling and motion with everything open. B15: the bell and the panel by touch, on two tablets and two phones, upright and
// on their side. B16: the sign-in ended while the page stayed open. B17: the box round an update's places. B18: the button
// at the bottom in each view, by pointer and by keyboard.
// Synthetic data, loopback only, no paid AI.
import { signIn } from "./internal-password-browser-test.mjs";
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const sourceRoot = fileURLToPath(new URL("..", import.meta.url));
const run = new SyntheticQuoteRun("whats-new");
const result = { cases: [], screenshots: {} };
const passed = (id) => result.cases.push({ id, result: "PASS" });

const change = (text, note = "", before = "") => ({ text, note, before });
const place = (id, name, ...changes) => ({ id, name, changes });
const update = (date, ...places) => ({ date, places });
const LATEST = update("2026-12-10",
  place("start", "Check these first", change("Every tick on a saved quote now saves by itself.", "To try things out, copy the quote first.", "A change could be lost.")),
  place("everywhere", "Everywhere", change("Reset Draft asks first on every step.", "", "One wrong click cleared the step."), change("Problems with a step show in one message."),
    change("Less waiting for the quote list.", "Most of all with many quotes.")),
  place("settings", "Settings", change("Admins: choose a template for each pricing reference.", "In Pricing Reference, Manage.")));
const OLDER = [
  update("2026-11-26", place("basis", "Quote Basis", change("Booth size from Known details.", "Type it there and the analysis offers to apply it."), change("Lines show in blocks."))),
  update("2026-11-18", place("output", "Output", change("Totals line up."))),
  update("2026-11-06", place("dashboard", "Dashboard", change("The quote list opens faster."))),
];
const NEWER = update("2026-12-20", place("dashboard", "Dashboard", change("The quote list shows who saved each quote.")));
const MARKUP = update("2026-12-12", place("start", "<b>Check</b> & \"these\"",
  change("<script>window.whatsNewInjected = 1</script> & \"quotes\"", "<img src=x onerror=\"window.whatsNewInjected = 2\"> & 'single'", "<svg onload=\"window.whatsNewInjected = 3\">")));
const lineOf = ({ date, places }) => ({ date, changes: places.reduce((sum, { changes }) => sum + changes.length, 0) });
const firstRead = (updates) => ({ latest: updates[0] || null, updates: updates.map(lineOf) });

// The updates the stubbed route answers with, as the server does: the newest in full and a line for each, or the one a
// date asks for. null answers a failed read with a support reference. A reply, when set, is answered exactly as given
// instead (status and raw body).
let served = [LATEST, ...OLDER];
let reply = null;
// While held, the route keeps every read waiting; release() lets them answer with what is served by then.
let held = null;
let reads = 0;
let olderReads = [];
const hold = () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  held = gate;
  return () => { held = null; release(); };
};
const NOTES_ROUTE = /\/api\/whats-new(\?|$)/;
const stub = (page) => page.route(NOTES_ROUTE, async (route) => {
  const date = new URL(route.request().url()).searchParams.get("date");
  if (date === null) reads += 1;
  else olderReads.push(date);
  if (held) await held;
  if (reply === "dropped") return route.abort("connectionreset");
  if (reply) return route.fulfill({ status: reply.status, contentType: "application/json", body: reply.body });
  if (served && date !== null) {
    const found = served.find((one) => one.date === date);
    return route.fulfill({ status: found ? 200 : 404, contentType: "application/json", body: JSON.stringify(found ? { update: found } : { error: "Not found", error_code: "NOT_FOUND" }) });
  }
  if (served) return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(firstRead(served)) });
  return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Request failed. Reference: ERR-0A1B2C3D."], error_reference: "ERR-0A1B2C3D" }) });
});

const ready = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionDashboardBusy
  && typeof whatsNewPanel !== "undefined" && whatsNewPanel.status !== "idle" && !whatsNewPanel.loading, null, { timeout: 60000 });

async function freshPage({ intercept = true, init = null, address = "", device = {} } = {}) {
  const page = await run.signedInPage({ address, device });
  if (init) await page.context().addInitScript(init);
  if (intercept) await stub(page);
  // The sign-in page already loaded the app once; load it again with the stub (and any init script) in place.
  await page.reload();
  await ready(page);
  return page;
}

const view = (page) => page.evaluate(() => {
  const anchor = document.querySelector("#whatsNewAnchor");
  const button = document.querySelector("#whatsNewButton");
  const panel = document.querySelector("#whatsNewPanel");
  const dot = anchor.querySelector(".whats-new-dot");
  const summary = document.querySelector("#whatsNewSummary");
  const footer = document.querySelector("#whatsNewFooter");
  return {
    dot: getComputedStyle(dot).display !== "none",
    name: button.getAttribute("aria-label"),
    expanded: button.getAttribute("aria-expanded"),
    open: !panel.hidden && getComputedStyle(panel).display !== "none",
    title: document.querySelector("#whatsNewTitle").textContent,
    summary: summary.hidden ? "" : summary.textContent,
    footer: footer.hidden ? "" : document.querySelector("#whatsNewViewButton").innerText.replace(/\s+/g, " ").trim(),
    mark: ["whatsNewBackMark", "whatsNewForwardMark"].filter((id) => document.getElementById(id).getClientRects().length).join(),
    places: [...panel.querySelectorAll(".whats-new-place")].map((node) => ({
      id: node.dataset.whatsNewPlace, name: node.querySelector(".whats-new-place-name").textContent,
      count: node.querySelector(".whats-new-place-count").firstChild.textContent, open: node.querySelector(".whats-new-place-button").getAttribute("aria-expanded"),
      shown: node.querySelector(".whats-new-place-changes").getClientRects().length > 0,
      changes: [...node.querySelectorAll(".whats-new-change")].map((item) => {
        const button = item.querySelector("button");
        const more = item.querySelector(".whats-new-note");
        return { text: item.querySelector(".whats-new-change-row span").textContent, note: more?.querySelector("p:not(.whats-new-before)")?.textContent || "",
          before: more?.querySelector(".whats-new-before")?.textContent || "", open: button ? button.getAttribute("aria-expanded") : null,
          shown: Boolean(more && more.getClientRects().length) };
      }),
    })),
    lines: [...panel.querySelectorAll(".whats-new-update")].map((line) => ({ date: line.dataset.whatsNewDate, when: line.querySelector("time").textContent,
      count: line.querySelector("small").textContent, isNew: Boolean(line.querySelector(".whats-new-badge")) })),
    notice: panel.querySelector(".whats-new-empty")?.textContent || "",
    seen: (() => { try { return localStorage.getItem("swooshz_whats_new_seen_v1"); } catch { return "blocked"; } })(),
  };
});

// The places as the panel must show them when an update opens: every one closed, its changes ready inside.
const closedPlaces = ({ places }) => places.map(({ id, name, changes }) => ({ id, name, count: String(changes.length), open: "false", shown: false,
  changes: changes.map(({ text, note, before }) => ({ text, note, before: before && `Before: ${before}`, open: note || before ? "false" : null, shown: false })) }));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const lines = (updates, fresh) => updates.map((one, index) => {
  const { date, changes } = lineOf(one);
  const [year, month, day] = date.split("-").map(Number);
  return { date, when: `${day} ${["Nov", "Dec"][month - 11]} ${year}`, count: changes === 1 ? "1 change" : `${changes} changes`, isNew: index < fresh };
});
// The one line for each update, from any view: an older update goes back by the latest.
const toList = async (page) => {
  for (let presses = 0; presses < 2 && (await view(page)).title !== "Older updates"; presses += 1) await page.locator("#whatsNewViewButton").click();
};
const focused = (page) => page.evaluate(() => document.activeElement?.id || document.activeElement?.dataset.whatsNewDate || "");

const open = async (page) => {
  await page.locator("#whatsNewButton").click();
  await page.waitForFunction(() => !document.querySelector("#whatsNewPanel").hidden);
  // Screenshots and boxes after the panel's short fade-in.
  await page.locator("#whatsNewPanel").evaluate((panel) => Promise.all(panel.getAnimations().map((animation) => animation.finished)));
};

try {
  await run.start({ raw: {} });

  // B1. First visit with notes: the dot and its name; opening shows the newest update, every place closed, and clears the dot, also after a reload.
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage();
    let seen = await view(page);
    assert(seen.dot && seen.name === "What's new, new update" && !seen.open && seen.expanded === "false", "B1: first visit has no dot", seen);
    assert(await page.locator("#whatsNewButton").getAttribute("title") === "What's new", "B1: the bell has no tooltip");
    await open(page);
    seen = await view(page);
    assert(seen.open && seen.expanded === "true" && seen.title === "Updated 10 Dec 2026" && seen.summary === "5 changes"
      && same(seen.places, closedPlaces(LATEST)) && !seen.lines.length && seen.footer === "Older updates",
    "B1: the open panel is not every place of the newest update, closed", seen);
    await page.locator("#whatsNewViewButton").click();
    seen = await view(page);
    assert(same(seen.lines, lines([LATEST, ...OLDER], 1)), "B1: a first visit marks more than the newest update New", seen);
    await page.locator("#whatsNewViewButton").click();
    seen = await view(page);
    assert(!seen.dot && seen.name === "What's new" && seen.seen === LATEST.date, "B1: opening did not clear the dot", seen);
    await page.locator("#whatsNewCloseButton").click();
    await open(page);
    assert(await focused(page) === "whatsNewCloseButton", "B1: opening did not move focus into the panel");
    await page.reload();
    await ready(page);
    seen = await view(page);
    assert(!seen.dot && seen.name === "What's new", "B1: the dot came back after a reload", seen);
    await page.context().close();
    passed("B1-first-visit-dot-new-and-seen");

    // B2. A newer update: the dot returns; only updates newer than the last seen are New in the list.
    const again = await freshPage({ init: () => {
      // Once only: a later reload keeps what the page itself wrote.
      if (!localStorage.getItem("swooshz_whats_new_seen_v1")) localStorage.setItem("swooshz_whats_new_seen_v1", "2026-11-18");
    } });
    seen = await view(again);
    assert(seen.dot && seen.name === "What's new, new update", "B2: newer notes did not show the dot", seen);
    await open(again);
    seen = await view(again);
    assert(seen.title === "Updated 10 Dec 2026" && same(seen.places, closedPlaces(LATEST)), "B2: the newest update did not open", seen);
    await again.locator("#whatsNewViewButton").click();
    seen = await view(again);
    assert(same(seen.lines, lines([LATEST, ...OLDER], 2)), "B2: the New updates are not exactly those newer than the last seen", seen);
    await again.locator("#whatsNewCloseButton").click();
    served = [NEWER, LATEST, ...OLDER];
    await again.reload();
    await ready(again);
    seen = await view(again);
    assert(seen.dot && seen.name === "What's new, new update", "B2: a newer note did not bring the dot back", seen);
    await open(again);
    seen = await view(again);
    assert(seen.title === "Updated 20 Dec 2026" && seen.summary === "1 change" && same(seen.places, closedPlaces(NEWER)), "B2: the newer update is not shown", seen);

    // B3. Older updates: one line for every update, newest first, in the same panel; a line opens that update in the
    // same folds; Back to the latest goes to the newest from the list and from an older update.
    await again.locator("#whatsNewViewButton").click();
    seen = await view(again);
    assert(seen.open && seen.title === "Older updates" && seen.summary === "One line for each. Press one to read it."
      && same(seen.lines, lines([NEWER, LATEST, ...OLDER], 1)) && !seen.places.length && seen.footer === "Back to the latest",
    "B3: Older updates is not one line for every update, newest first", seen);
    assert(await focused(again) === "whatsNewCloseButton", "B3: the focus is not at the top of the list", { focus: await focused(again) });
    assert(await again.locator(".whats-new-panel").count() === 1 && await again.locator('[aria-modal="true"]:visible').count() === 0,
      "B3: Older updates opened a second dialog");
    await again.locator(`.whats-new-update[data-whats-new-date="${OLDER[0].date}"]`).click();
    await again.waitForFunction(() => document.querySelector(".whats-new-place"));
    seen = await view(again);
    assert(seen.title === "Updated 26 Nov 2026" && seen.summary === "2 changes" && same(seen.places, closedPlaces(OLDER[0]))
      && seen.footer === "Back to the latest" && await focused(again) === "whatsNewCloseButton", "B3: a line did not open its update", seen);
    await again.locator("#whatsNewViewButton").click();
    seen = await view(again);
    assert(seen.title === "Updated 20 Dec 2026" && seen.footer === "Older updates" && same(seen.places, closedPlaces(NEWER)), "B3: Back to the latest did not return", seen);
    // The newest update's own line shows it too, and asks for nothing.
    olderReads = [];
    await again.locator("#whatsNewViewButton").click();
    await again.locator(`.whats-new-update[data-whats-new-date="${NEWER.date}"]`).click();
    seen = await view(again);
    assert(seen.title === "Updated 20 Dec 2026" && same(seen.places, closedPlaces(NEWER)) && !olderReads.length, "B3: the newest update's line did not show it", { seen, olderReads });
    await again.context().close();
    passed("B2-newer-note-dot-returns-only-newer-are-new");
    passed("B3-older-updates-and-back");
  }

  // B4. No notes: "No updates yet", no dot, no footer. B5. A failed read: the same layout says the updates could not be
  // loaded, with its support reference; no dot; the rest of the app still works.
  {
    served = [];
    const page = await freshPage();
    let seen = await view(page);
    assert(!seen.dot && seen.name === "What's new", "B4: an empty list shows the dot", seen);
    await open(page);
    seen = await view(page);
    assert(seen.title === "What's new" && !seen.summary && !seen.footer && !seen.places.length
      && seen.notice === "No updates yetChanges show here after each update to the app.", "B4: the empty state is wrong", seen);
    const emptyLook = await page.evaluate(() => {
      const box = document.querySelector(".whats-new-empty");
      const style = getComputedStyle(box);
      const panel = document.querySelector("#whatsNewPanel").getBoundingClientRect();
      return { className: box.className, border: style.border, background: style.backgroundColor, color: style.color,
        strong: getComputedStyle(box.querySelector("strong")).color, panelWidth: Math.round(panel.width), header: Math.round(document.querySelector(".whats-new-header").getBoundingClientRect().height) };
    });
    await page.locator("#whatsNewCloseButton").click();
    await page.context().close();
    passed("B4-empty-list");

    served = null;
    const failed = await freshPage();
    seen = await view(failed);
    assert(!seen.dot && seen.name === "What's new", "B5: a failed read shows the dot", seen);
    await open(failed);
    seen = await view(failed);
    assert(seen.title === "What's new" && !seen.summary && !seen.footer && !seen.places.length
      && seen.notice === "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected. Reference: ERR-0A1B2C3D. Code: INTERNAL_ERROR.",
    "B5: the error state is wrong", seen);
    const errorLook = await failed.evaluate(() => {
      const box = document.querySelector(".whats-new-empty");
      const style = getComputedStyle(box);
      const panel = document.querySelector("#whatsNewPanel").getBoundingClientRect();
      return { className: box.className, border: style.border, background: style.backgroundColor, color: style.color,
        strong: getComputedStyle(box.querySelector("strong")).color, panelWidth: Math.round(panel.width), header: Math.round(document.querySelector(".whats-new-header").getBoundingClientRect().height) };
    });
    assert(JSON.stringify(errorLook) === JSON.stringify(emptyLook), "B5: the error state does not look like the empty state", { emptyLook, errorLook });
    result.screenshots.error = path.join(run.runRoot, "whats-new-error-1440.png");
    await failed.setViewportSize({ width: 1440, height: 900 });
    await failed.screenshot({ path: result.screenshots.error });
    // Opening again tries again; a good answer then shows the notes.
    await failed.locator("#whatsNewCloseButton").click();
    served = [LATEST];
    await open(failed);
    await failed.waitForFunction(() => whatsNewPanel.status === "ready");
    seen = await view(failed);
    assert(seen.title === "Updated 10 Dec 2026" && same(seen.places, closedPlaces(LATEST)) && !seen.footer, "B5: opening again did not try again", seen);
    await failed.locator("#whatsNewCloseButton").click();
    passed("B5-failed-read-same-layout-as-empty");

    // B5 wrong shape, on the same page (sign-ins are limited to 10 a minute per client). A list that is not in the
    // expected shape shows the error state, never part of it: each bad answer also carries good parts newer than what was
    // just seen, so a reader that dropped only the bad part, or stopped at it, would show a place and the dot.
    // Only a well-formed ERR- reference is ever shown.
    const answer = (body) => ({ status: 200, body: JSON.stringify(body) });
    const good = firstRead([NEWER, LATEST]);
    const withLine = (line) => answer({ ...good, updates: [...good.updates, line] });
    const withPlace = (bad) => answer({ ...good, latest: { ...NEWER, places: [...NEWER.places, bad] } });
    const withChange = (bad) => withPlace({ id: "output", name: "Output", changes: [change("A good change."), bad] });
    const ERROR_TEXT = "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected. Code: INTERNAL_ERROR.";
    const cases = [
      ["bad month", withLine({ date: "2026-13-01", changes: 1 })],
      ["bad day", withLine({ date: "2026-11-32", changes: 1 })],
      ["date not text", withLine({ date: 20261101, changes: 1 })],
      ["count not a number", withLine({ date: "2026-11-01", changes: "1" })],
      ["no count", withLine({ date: "2026-11-01" })],
      ["null line", withLine(null)],
      ["unknown place", withPlace({ id: "constructor", name: "Somewhere", changes: [change("A change.")] })],
      ["place without a name", withPlace({ id: "output", name: " ", changes: [change("A change.")] })],
      ["place without changes", withPlace({ id: "output", name: "Output", changes: [] })],
      ["null place", withPlace(null)],
      ["blank change", withChange(change("   "))],
      ["change not text", withChange(change(3))],
      ["note not text", withChange(change("A change.", ["A note."]))],
      ["no before", withChange({ text: "A change.", note: "" })],
      ["null change", withChange(null)],
      ["places not a list", answer({ ...good, latest: { date: NEWER.date, places: "Output" } })],
      ["newest is not the first line", answer({ ...good, latest: { ...LATEST, date: "2026-12-19" } })],
      ["newest missing", answer({ ...good, latest: null })],
      ["newest without lines", answer({ ...good, updates: [] })],
      ["lines as text", answer({ ...good, updates: JSON.stringify(good.updates) })],
      ["the former format", answer({ entries: [{ date: NEWER.date, title: "A title", points: ["A point."] }] })],
      ["bare list", answer(good.updates)],
      ["not JSON", { status: 200, body: "<html><body>Updates</body></html>" }],
      ["odd reference", { status: 500, body: JSON.stringify({ status: "failed", error_reference: "ERR-<b>12</b>" }) }],
    ];
    const problems = [];
    for (const [name, answer] of cases) {
      reply = answer;
      await failed.reload();
      await ready(failed);
      const before = await view(failed);
      await open(failed);
      const seen = await view(failed);
      const status = await failed.evaluate(() => whatsNewPanel.status);
      if (before.dot || before.name !== "What's new") problems.push({ name, problem: "dot shown", before });
      if (status !== "error" || seen.title !== "What's new" || seen.summary || seen.footer || seen.places.length || seen.lines.length
        || seen.notice !== ERROR_TEXT) problems.push({ name, problem: "not the error state", status, seen });
      await failed.locator("#whatsNewCloseButton").click();
    }
    reply = null;
    assert(!problems.length, "B5 wrong shape: a badly shaped list did not show the error state", problems);
    // The rest of the app still works.
    await failed.locator("#newQuoteButton").click();
    await failed.locator("#imageIntake").waitFor({ state: "visible" });
    await failed.context().close();
    passed("B5-wrong-shape-list-shows-error-state");
  }

  // B6. Note text that looks like markup shows as text and runs nothing.
  {
    served = [MARKUP, LATEST];
    const page = await freshPage();
    await open(page);
    const seen = await view(page);
    assert(same(seen.places, closedPlaces(MARKUP)), "B6: note text did not show as text", seen);
    const injected = await page.evaluate(() => ({ flag: window.whatsNewInjected ?? null,
      nodes: document.querySelectorAll("#whatsNewPanel script, #whatsNewPanel img, #whatsNewBody b:not(.whats-new-before > b), #whatsNewPanel [onload]").length }));
    assert(injected.flag === null && injected.nodes === 0, "B6: note text became markup", injected);
    await page.context().close();
    passed("B6-markup-shows-as-text");
  }

  // B7. Keyboard and pointer: Tab reaches every control with a visible focus ring; Escape closes only the panel and
  // gives the bell its focus back; a click outside closes it; it does not open over an open dialog; a dialog opened over
  // it closes first on Escape.
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage();
    // Keyboard first, so the browser shows focus rings: Tab back from New Quote.
    await page.locator("#newQuoteButton").focus();
    await page.keyboard.press("Shift+Tab");
    const reached = await page.evaluate(() => document.activeElement?.id || document.activeElement?.tagName);
    assert(reached === "whatsNewButton", "B7: Tab does not reach the bell", { reached });
    const ring = (selector) => page.evaluate((selector) => {
      const node = document.activeElement;
      const style = getComputedStyle(node);
      return { matches: node.matches(selector), visible: node.matches(":focus-visible"), outline: style.outlineStyle, width: style.outlineWidth };
    }, selector);
    let focus = await ring("#whatsNewButton");
    assert(focus.matches && focus.visible && focus.outline !== "none" && focus.width !== "0px", "B7: the bell has no focus ring", focus);
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => !document.querySelector("#whatsNewPanel").hidden);
    const order = ["#whatsNewCloseButton", ...LATEST.places.map(({ id }) => `#whatsNewPlace-${id}`), "#whatsNewViewButton"];
    for (const [index, selector] of order.entries()) {
      if (index) await page.keyboard.press("Tab");
      focus = await ring(selector);
      assert(focus.matches && focus.visible && focus.outline !== "none" && focus.width !== "0px", "B7: Tab does not reach " + selector + " with a ring", focus);
    }
    await page.keyboard.press("Escape");
    let seen = await view(page);
    assert(!seen.open && seen.expanded === "false" && await page.evaluate(() => document.activeElement?.id) === "whatsNewButton",
      "B7: Escape did not close the panel back to the bell", seen);
    // Escape closes only the panel: a step message open underneath stays.
    await page.evaluate(() => stepMessagePopup.show(["Synthetic step message"], "error"));
    await open(page);
    await page.keyboard.press("Escape");
    assert(!(await view(page)).open && await page.evaluate(() => stepMessagePopup.isOpen()), "B7: Escape closed more than the panel");
    await page.evaluate(() => stepMessagePopup.dismiss());
    await open(page);
    await page.mouse.click(20, 600);
    assert(!(await view(page)).open, "B7: a click outside did not close the panel");
    await open(page);
    await page.locator("#whatsNewButton").click();
    assert(!(await view(page)).open, "B7: the bell did not close the panel");
    // A dialog that opens while the panel is open covers it: Escape closes that dialog first and leaves the panel, and
    // the next Escape closes the panel. While a dialog that cannot be dismissed shows (an export running), neither closes.
    const saved = await run.api(page, "POST", "/api/quote-sessions", {
      session_id: "quote-whats-new-escape", customer_summary: { customer_name: "Synthetic Customer" },
      commercials: { currency: "SGD", tax_label: "GST", tax_rate: 0.09 }, status: { quote_generated: false },
    });
    assert(saved.status === 200, "B7: the synthetic quote was not saved", saved);
    await page.reload();
    await ready(page);
    const layers = () => page.evaluate(() => ({
      dialogs: [...document.querySelectorAll('[aria-modal="true"]')].filter((dialog) => !dialog.hidden && dialog.getClientRects().length).map((dialog) => dialog.id),
      panel: whatsNewPanel.isOpen(), focus: document.activeElement?.id || "",
    }));
    const covering = [
      // The delete question. The Delete key does not open it from here, as the panel covers the Dashboard (#443 row 25).
      { dialog: "quoteSessionDeleteModal", show: () => page.evaluate(() => requestQuoteSessionDelete("quote-whats-new-escape")) },
      // A save refused while the panel is open.
      { dialog: "excelGeneratingModal", show: () => page.evaluate(() => showQuoteNotSavedModal("Synthetic message")) },
      // An export still running: its dialog has no way out until it finishes.
      { dialog: "excelGeneratingModal", show: () => page.evaluate(() => showExcelGeneratingModal()), finish: () => page.evaluate(() => hideExcelGeneratingModal()) },
    ];
    await page.locator('[data-quote-session-id="quote-whats-new-escape"]').first().click();
    const wrong = [];
    for (const [index, { dialog, show, finish }] of covering.entries()) {
      await open(page);
      await show();
      await page.locator("#" + dialog).waitFor({ state: "visible" });
      const before = await layers();
      await page.keyboard.press("Escape");
      const first = await layers();
      if (!before.panel || before.dialogs.join() !== dialog || !first.panel || first.dialogs.join() !== (finish ? dialog : "")) wrong.push({ index, dialog, before, first });
      if (finish) await finish();
      await page.keyboard.press("Escape");
      const second = await layers();
      if (second.panel || second.dialogs.length || second.focus !== "whatsNewButton") wrong.push({ index, dialog, second });
    }
    assert(!wrong.length, "B7: Escape did not close the dialog over the panel first", wrong);
    assert(await page.locator('[data-quote-session-id="quote-whats-new-escape"]').count() >= 1, "B7: Escape on the delete dialog removed the quote");
    // Settings is a dialog: the panel does not open over it.
    await page.locator("#settingsButton").click();
    await page.waitForFunction(() => [...document.querySelectorAll('[aria-modal="true"]')].some((dialog) => !dialog.hidden && dialog.getClientRects().length));
    await page.evaluate(() => whatsNewPanel.open());
    assert(!(await view(page)).open, "B7: the panel opened over a dialog");
    await page.context().close();
    passed("B7-keyboard-escape-click-outside-dialog");
    passed("B7-escape-closes-a-dialog-over-the-panel-first");
  }

  // B8. The top bar at six widths: no sideways scroll, nothing overlaps, and with the panel closed every existing
  // control keeps its place and order against the base app (the bell removed and the title row's room taken back).
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage();
    const CONTROLS = ["#topbarBrandButton h1", "#topbarBrandButton .brand-mark", "#topbarAuthState", ".topbar-privacy-link[href='/terms']",
      ".topbar-privacy-link[href='/privacy']", "#newQuoteButton", "#settingsButton", "#newQuoteButton span", "#settingsButton span", ".topbar"];
    const boxes = () => page.evaluate((selectors) => Object.fromEntries(selectors.map((selector) => {
      const node = document.querySelector(selector);
      // The title is measured by its text, since its box also holds the room kept for the bell.
      let box = node && node.getClientRects().length ? node.getBoundingClientRect() : null;
      if (box && node.tagName === "H1") {
        const range = document.createRange();
        range.selectNodeContents(node);
        box = range.getBoundingClientRect();
      }
      return [selector, box && { x: Math.round(box.x), y: Math.round(box.y), w: Math.round(box.width), h: Math.round(box.height) }];
    })), CONTROLS);
    // The base app: the bell hidden, which also drops the room the title keeps for it and the rules for the tight row
    // (every top-bar rule this change adds holds only while the bell shows).
    const base = (on) => page.evaluate((on) => { document.querySelector("#whatsNewAnchor").hidden = on; }, on);
    // 1280 sits in the band (about 1261 to 1330 px) where the bar is one tight row. 520 sits in the band (504 to 551
    // px) where the one-line title has no room left for the bell and wraps, so only order, overlap and scroll count.
    for (const [width, height] of [[1440, 900], [1280, 800], [1024, 800], [880, 900], [520, 900], [375, 812]]) {
      await page.setViewportSize({ width, height });
      const after = await boxes();
      const bell = await page.locator("#whatsNewButton").boundingBox();
      await base(true);
      const before = await boxes();
      await base(false);
      const mobile = width <= 880;
      const titleWraps = width >= 504 && width <= 551;
      for (const selector of CONTROLS) {
        const a = after[selector];
        const b = before[selector];
        assert(Boolean(a) === Boolean(b), `B8 ${width}: ${selector} shown differently`, { a, b });
        if (!a || titleWraps) continue;
        if (selector === "#topbarBrandButton h1" && mobile) {
          // The title's box holds the room kept for the bell; its text keeps its place and number of lines.
          assert(a.x === b.x && a.y === b.y && a.h === b.h, `B8 ${width}: the title moved`, { a, b });
        } else if (selector === "#topbarBrandButton h1") {
          // The title may wrap onto a second line where the bar is tight (it already does below 1280 px), but starts in
          // the same place (in the wrapped bar, as far left as the logo is squeezed) and stays centred on the same line.
          const logo = "#topbarBrandButton .brand-mark";
          const shift = width <= 1260 ? before[logo].w - after[logo].w : 0;
          assert(a.x === b.x - shift && Math.abs((a.y + a.h / 2) - (b.y + b.h / 2)) <= 1, `B8 ${width}: the title moved`, { a, b });
        } else if (selector === "#topbarBrandButton .brand-mark" && !mobile && width <= 1260) {
          // The wrapped bar: the bell's room may squeeze the logo (already squeezed on base) by up to 2 px.
          assert(a.y === b.y && a.h === b.h && b.w - a.w >= 0 && b.w - a.w <= 2, `B8 ${width}: the logo changed`, { a, b });
        } else if (mobile || [".topbar", "#topbarBrandButton .brand-mark"].includes(selector)) {
          // On phones the bell sits in the title row, so nothing moves; the logo and the top bar's height never change.
          assert(JSON.stringify(a) === JSON.stringify(b), `B8 ${width}: ${selector} moved`, { a, b });
        } else {
          // Wide screens: the bell stands before New Quote, so a control may slide sideways but keeps its row and size,
          // and a label keeps one line.
          assert(a.y === b.y && a.w === b.w && a.h === b.h, `B8 ${width}: ${selector} changed row or size`, { a, b });
        }
      }
      // The same reading order as the base app, row by row.
      const order = (set) => CONTROLS.filter((selector) => set[selector] && !selector.includes(" ") && selector !== ".topbar")
        .sort((x, y) => set[x].y - set[y].y || set[x].x - set[y].x).join(" > ");
      assert(order(after) === order(before), `B8 ${width}: the top bar's order changed`, { after: order(after), before: order(before) });
      // The bell stays clear of each title line it is level with (a line's box also holds empty space above and below
      // its letters, so the title's own box is not used for this).
      const lines = await page.evaluate(() => {
        const range = document.createRange();
        range.selectNodeContents(document.querySelector("#topbarBrandButton h1"));
        return [...range.getClientRects()].map((line) => ({ left: line.left, right: line.right, middle: line.top + line.height / 2 }));
      });
      for (const line of lines) {
        const level = line.middle >= bell.y && line.middle <= bell.y + bell.height;
        assert(!level || line.right + 4 <= bell.x || bell.x + bell.width + 4 <= line.left, `B8 ${width}: the bell covers the title`, { line, bell });
      }
      const placed = Object.entries(after).filter(([selector, box]) => box && selector !== "#topbarBrandButton h1").map(([selector, box]) => ({ selector, ...box }));
      placed.push({ selector: "bell", x: bell.x, y: bell.y, w: bell.width, h: bell.height });
      for (const first of placed) {
        for (const second of placed) {
          const nested = (x, y) => x.selector === ".topbar" || x.selector.startsWith("#topbarBrandButton") && y.selector.startsWith("#topbarBrandButton")
            || y.selector.startsWith(x.selector + " ");
          if (first === second || nested(first, second) || nested(second, first)) continue;
          const overlap = first.x < second.x + second.w - 1 && second.x < first.x + first.w - 1 && first.y < second.y + second.h - 1 && second.y < first.y + first.h - 1;
          assert(!overlap, `B8 ${width}: ${first.selector} overlaps ${second.selector}`, { first, second });
        }
      }
      const scroll = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      assert(scroll <= 0, `B8 ${width}: the page scrolls sideways with the panel closed`, { scroll });
      assert(!mobile || bell.width >= 44 && bell.height >= 44, `B8 ${width}: the bell is smaller than 44 px on a phone`, bell);
      const closedShot = path.join(run.runRoot, `whats-new-closed-${width}.png`);
      await page.screenshot({ path: closedShot });
      await open(page);
      const openState = await page.evaluate(() => {
        const panel = document.querySelector("#whatsNewPanel").getBoundingClientRect();
        const close = document.querySelector("#whatsNewCloseButton").getBoundingClientRect();
        const backdrop = document.querySelector("#whatsNewBackdrop");
        const dim = backdrop.hidden ? null : backdrop.getBoundingClientRect();
        return { panel: { left: panel.left, right: panel.right, top: panel.top, bottom: panel.bottom }, close: { w: close.width, h: close.height },
          dim: dim && { left: dim.left, top: dim.top, right: dim.right, bottom: dim.bottom, shown: getComputedStyle(backdrop).display !== "none" },
          scroll: document.documentElement.scrollWidth - document.documentElement.clientWidth, viewport: { w: innerWidth, h: innerHeight } };
      });
      assert(openState.panel.left >= 0 && openState.panel.right <= openState.viewport.w && openState.panel.top >= 0
        && openState.panel.bottom <= openState.viewport.h && openState.scroll <= 0, `B8 ${width}: the open panel does not fit the screen`, openState);
      if (mobile) {
        assert(openState.close.w >= 44 && openState.close.h >= 44, `B8 ${width}: the close X is smaller than 44 px on a phone`, openState);
        assert(openState.dim?.shown && openState.dim.left <= 0 && openState.dim.top <= 0 && openState.dim.right >= openState.viewport.w
          && openState.dim.bottom >= openState.viewport.h, `B8 ${width}: the dim does not cover the screen`, openState);
      } else {
        assert(!openState.dim || !openState.dim.shown, `B8 ${width}: a wide screen shows the dim`, openState);
      }
      const openShot = path.join(run.runRoot, `whats-new-open-${width}.png`);
      await page.screenshot({ path: openShot });
      if (mobile && width < 640) {
        // A tap on the dimmed page lands on the dim, not on what is underneath, and closes the panel.
        const spot = { x: 12, y: 40 };
        const hit = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.id || "", spot);
        assert(hit === "whatsNewBackdrop", `B8 ${width}: a tap above the sheet reaches the page underneath`, { hit });
        await page.mouse.click(spot.x, spot.y);
        const after = await page.evaluate(() => ({ open: !document.querySelector("#whatsNewPanel").hidden, focus: document.activeElement?.id }));
        assert(!after.open && after.focus === "whatsNewButton", `B8 ${width}: a tap on the dim did not close the panel`, after);
      } else {
        await page.locator("#whatsNewCloseButton").click();
      }
      result.screenshots[width] = { closed: closedShot, open: openShot };
    }
    await page.context().close();
    passed("B8-top-bar-at-six-widths");
  }

  // B8 sweep. Every width from 300 to 1340 px, on the dashboard and in the quote workspace (its top bar shows
  // Dashboard as well): against the base app (the bell hidden) the logo, the title's lines, each button label's lines
  // and the top bar's height stay the same, except where the bell needs room (about 500 to 560 px the title wraps; from
  // 1261 px the one-row bar keeps the logo at 40 px and labels on one line, and the title may take a second line but
  // never a third, with the bar never taller). Nothing scrolls
  // sideways, and the open panel stays fully on the screen, also on tablet sizes and short windows.
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage();
    const measure = () => page.evaluate(() => {
      const anchor = document.querySelector("#whatsNewAnchor");
      const lines = (selector) => {
        const node = document.querySelector(selector);
        if (!node || !node.getClientRects().length) return null;
        const range = document.createRange();
        range.selectNodeContents(node);
        return new Set([...range.getClientRects()].filter((line) => line.width > 0).map((line) => Math.round(line.top))).size;
      };
      const box = (selector) => {
        const node = document.querySelector(selector);
        if (!node || !node.getClientRects().length) return null;
        const rect = node.getBoundingClientRect();
        return { w: Math.round(rect.width), h: Math.round(rect.height) };
      };
      const bar = () => ({ mark: box("#topbarBrandButton .brand-mark"), topbar: box(".topbar")?.h, title: lines("#topbarBrandButton h1"),
        labels: ["#newQuoteButton span", "#settingsButton span", "#backToDashboardButton span"].map(lines) });
      const after = bar();
      anchor.hidden = true;
      const before = bar();
      anchor.hidden = false;
      const scroll = document.documentElement.scrollWidth - document.documentElement.clientWidth;
      whatsNewPanel.open();
      const panel = document.querySelector("#whatsNewPanel");
      panel.getAnimations().forEach((animation) => animation.finish());
      const rect = panel.getBoundingClientRect();
      const footer = document.querySelector("#whatsNewFooter");
      const footerBottom = footer.hidden ? 0 : footer.getBoundingClientRect().bottom;
      const fits = whatsNewPanel.isOpen() && rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight
        && footerBottom <= innerHeight && document.documentElement.scrollWidth <= document.documentElement.clientWidth;
      const placed = { left: Math.round(rect.left), right: Math.round(rect.right), top: Math.round(rect.top), bottom: Math.round(rect.bottom) };
      whatsNewPanel.close();
      return { after, before, scroll, fits, placed };
    });
    const failures = [];
    const sweep = async (viewName) => {
      for (let width = 300; width <= 1340; width += 1) {
        await page.setViewportSize({ width, height: 600 });
        const { after, before, scroll, fits, placed } = await measure();
        // The room kept for the bell starts at 500 px; where the one-line title then wraps depends a little on font
        // rendering (504 to 551 px on Windows, from 502 px on Linux), so the band allows a few pixels either side.
        const titleBand = width >= 500 && width <= 560;
        const tightRow = width >= 1261;
        const problems = [];
        if (scroll > 0) problems.push("sideways scroll");
        if (!fits) problems.push("panel off screen " + JSON.stringify(placed));
        if (tightRow) {
          if (after.mark.w !== 40) problems.push("logo not 40 px");
          if (after.labels.some((count) => count !== null && count !== 1)) problems.push("a label on two lines");
          // The title may take a second line here (about 1271 to 1324 px), never a third, and the bar never grows.
          if (after.title > 2) problems.push(`title lines ${before.title} -> ${after.title}`);
          if (after.topbar > before.topbar) problems.push(`top bar height ${before.topbar} -> ${after.topbar}`);
        } else {
          // The base app already squeezes the logo where the title row is short of room. The bell takes room in the
          // wrapped bar (881 to 1260 px) and the title row keeps room for it (about 500 to 560 px), so there the logo may be
          // up to 2 or 4 px narrower, never wider; elsewhere it is the base one exactly.
          const squeeze = titleBand ? 4 : width >= 881 ? 2 : 0;
          const narrower = before.mark.w - after.mark.w;
          if (after.mark.h !== before.mark.h || narrower < 0 || narrower > squeeze) problems.push("logo changed " + JSON.stringify({ after: after.mark, before: before.mark }));
          if (JSON.stringify(after.labels) !== JSON.stringify(before.labels)) problems.push("label lines changed " + JSON.stringify({ after: after.labels, before: before.labels }));
          if (!titleBand && after.title !== before.title) problems.push(`title lines ${before.title} -> ${after.title}`);
          if (!titleBand && after.topbar !== before.topbar) problems.push(`top bar height ${before.topbar} -> ${after.topbar}`);
        }
        if (problems.length) failures.push(`${viewName} ${width}: ${problems.join("; ")}`);
      }
      // Tablet sizes and short windows: the open panel stays on the screen.
      for (const [width, height] of [[1024, 768], [1080, 810], [1133, 744], [1180, 820], [1194, 834], [1366, 1024], [881, 500], [940, 500], [1100, 500], [1260, 500]]) {
        await page.setViewportSize({ width, height });
        const { fits, placed } = await measure();
        if (!fits) failures.push(`${viewName} ${width}x${height}: panel off screen ${JSON.stringify(placed)}`);
      }
    };
    await sweep("dashboard");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await sweep("workspace");
    assert(!failures.length, "B8 sweep: the top bar or the panel differs from the base app", failures.slice(0, 40));
    await page.context().close();
    passed("B8-top-bar-width-sweep");
  }

  // B9. Blocked storage: the dot shows, the panel opens, nothing throws, and the dot clears for this page.
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage({ init: () => {
      const key = "swooshz_whats_new_seen_v1";
      const getItem = Storage.prototype.getItem;
      const setItem = Storage.prototype.setItem;
      Storage.prototype.getItem = function (name) { if (name === key) throw new DOMException("Blocked", "SecurityError"); return getItem.call(this, name); };
      Storage.prototype.setItem = function (name, value) { if (name === key) throw new DOMException("Blocked", "SecurityError"); return setItem.call(this, name, value); };
    } });
    let seen = await view(page);
    assert(seen.dot, "B9: blocked storage hid the dot", seen);
    await open(page);
    seen = await view(page);
    assert(seen.open && same(seen.places, closedPlaces(LATEST)) && !seen.dot, "B9: blocked storage broke the panel", seen);
    await page.context().close();
    passed("B9-blocked-storage");
  }

  // B10. A slow reply: the panel says "Loading updates" with the app's typing dots, in the "No updates yet" box, on
  // first load and on a retry, and gives way to whatever the read brings. It never covers notes already shown.
  {
    served = [];
    // Its own client: the cases above can use up the ten sign-ins a minute one client gets.
    const page = await freshPage({ address: "198.51.100.10" });
    const problems = [];
    const check = (name, ok, detail) => { if (!ok) problems.push({ name, detail }); };
    const LOADING = "Loading updates";
    const ERROR_TEXT = "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected.";
    const look = () => page.evaluate(() => {
      const box = document.querySelector(".whats-new-empty");
      const style = box && getComputedStyle(box);
      const strong = box && getComputedStyle(box.querySelector("strong"));
      const text = (node) => [node.fontSize, node.fontWeight, node.color, node.lineHeight, node.marginBottom];
      return box && { border: style.border, radius: style.borderRadius, padding: style.padding, background: style.backgroundColor,
        box: text(style), strong: text(strong), width: Math.round(box.getBoundingClientRect().width), boxes: document.querySelectorAll(".whats-new-empty").length };
    });
    const dots = () => page.evaluate(() => {
      const group = document.querySelector("#whatsNewNotice .basis-chat-typing-dots");
      return group && { hidden: group.getAttribute("aria-hidden"), live: Boolean(group.closest('[aria-live="polite"]')),
        nestedLive: document.querySelectorAll("#whatsNewNotice [aria-live], #whatsNewNotice [role=status], #whatsNewNotice [aria-busy=true]").length,
        dots: [...group.children].map((dot) => {
          const style = getComputedStyle(dot);
          return { shown: dot.getBoundingClientRect().width > 0, name: style.animationName, count: style.animationIterationCount, seconds: parseFloat(style.animationDuration) };
        }) };
    });
    // Every text the panel's notice and body show from now on, one per change.
    const watch = () => page.evaluate(() => {
      const parts = ["#whatsNewNotice", "#whatsNewBody"].map((id) => document.querySelector(id));
      window.whatsNewTexts = [];
      window.whatsNewWatch?.disconnect();
      window.whatsNewWatch = new MutationObserver(() => window.whatsNewTexts.push(parts.map((part) => part.textContent).join("|")));
      parts.forEach((part) => window.whatsNewWatch.observe(part, { childList: true, subtree: true, characterData: true }));
    });
    const texts = () => page.evaluate(() => window.whatsNewTexts);
    const settled = () => page.waitForFunction(() => !whatsNewPanel.loading && ["ready", "error"].includes(whatsNewPanel.status));
    const closeIt = () => page.locator("#whatsNewCloseButton").click();
    const isLoading = (seen) => seen.open && seen.notice === LOADING && seen.title === "What's new" && !seen.summary && !seen.footer
      && !seen.places.length && !seen.lines.length && !seen.dot && seen.name === "What's new";
    // The page as it stands while its first read still waits.
    const reloadHeld = async () => {
      const release = hold();
      await page.reload();
      await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionDashboardBusy
        && typeof whatsNewPanel !== "undefined" && Boolean(whatsNewPanel.loading), null, { timeout: 60000 });
      return release;
    };
    await open(page);
    const emptyLook = await look();

    // First load, slow: loading, the same after closing and opening again, then the notes.
    let release = await reloadHeld();
    served = [LATEST, ...OLDER];
    const before = reads;
    await open(page);
    let seen = await view(page);
    check("first load", isLoading(seen), seen);
    check("same box as No updates yet", JSON.stringify(await look()) === JSON.stringify(emptyLook), { loading: await look(), emptyLook });
    const moving = await dots();
    check("dots", moving?.hidden === "true" && moving.live && moving.nestedLive === 0 && moving.dots.length === 3
      && moving.dots.every((dot) => dot.shown && dot.name === "busy-pulse" && dot.count === "infinite" && dot.seconds > 0.5), moving);
    for (const [name, width, height] of [["desktop", 1440, 900], ["mobile", 375, 812]]) {
      await page.setViewportSize({ width, height });
      const fits = await page.evaluate(() => {
        const panel = document.querySelector("#whatsNewPanel").getBoundingClientRect();
        return panel.left >= 0 && panel.right <= innerWidth && panel.bottom <= innerHeight && document.documentElement.scrollWidth <= document.documentElement.clientWidth;
      });
      check("fits " + name, fits);
      result.screenshots["loading-" + name] = path.join(run.runRoot, `whats-new-loading-${width}.png`);
      await page.screenshot({ path: result.screenshots["loading-" + name] });
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    // Less motion: the app's one rule stops these dots too; they stay visible.
    await page.emulateMedia({ reducedMotion: "reduce" });
    const still = await dots();
    check("reduced motion", still?.dots.length === 3 && still.dots.every((dot) => dot.shown && dot.count === "1" && dot.seconds < 0.001), still);
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await closeIt();
    await open(page);
    seen = await view(page);
    check("reopened while loading", isLoading(seen), seen);
    check("one read for both openings", reads === before, { before, reads });
    await watch();
    release();
    await settled();
    seen = await view(page);
    check("notes replace loading", seen.title === "Updated 10 Dec 2026" && same(seen.places, closedPlaces(LATEST)) && !seen.notice
      && seen.footer === "Older updates", seen);
    check("focus stays", await page.evaluate(() => document.activeElement?.id) === "whatsNewCloseButton");
    check("one change to the notes", (await texts()).length === 1, await texts());
    // Notes already shown: opening again, or reading again behind them, never shows loading.
    await watch();
    await closeIt();
    await open(page);
    release = hold();
    const again = page.evaluate(() => whatsNewPanel.load());
    await page.waitForFunction(() => Boolean(whatsNewPanel.loading));
    await page.locator("#whatsNewViewButton").click();
    seen = await view(page);
    check("notes stay while read again", seen.title === "Older updates" && seen.lines.length === 4 && !seen.notice, seen);
    release();
    await again;
    check("no loading over notes", !(await texts()).some((text) => text.includes(LOADING)), await texts());

    // Closed while loading: the reply lands unseen (the dot shows for a newer note), and opening shows the notes at once.
    release = await reloadHeld();
    served = [NEWER, LATEST];
    await open(page);
    check("loading before closing", isLoading(await view(page)), await view(page));
    await closeIt();
    release();
    await settled();
    seen = await view(page);
    check("dot after a closed load", !seen.open && seen.dot, seen);
    await watch();
    await open(page);
    seen = await view(page);
    check("opened after a closed load", seen.title === "Updated 20 Dec 2026" && same(seen.places, closedPlaces(NEWER))
      && !(await texts()).some((text) => text.includes(LOADING)), { seen, texts: await texts() });

    // Failed first load: loading, then the error. Each retry: the old error goes, loading, then what the read brings.
    release = await reloadHeld();
    await open(page);
    check("loading before a failed read", isLoading(await view(page)), await view(page));
    served = null;
    release();
    await settled();
    seen = await view(page);
    check("error replaces loading", seen.notice === ERROR_TEXT + " Reference: ERR-0A1B2C3D. Code: INTERNAL_ERROR.", seen);
    for (const [name, answer, notes, expected] of [
      ["retry, reply lost", "dropped", null, ERROR_TEXT + " Code: CONNECTION_LOST."],
      ["retry, fails again", null, null, ERROR_TEXT + " Reference: ERR-0A1B2C3D. Code: INTERNAL_ERROR."],
      ["retry, no notes", null, [], "No updates yetChanges show here after each update to the app."],
    ]) {
      await closeIt();
      release = hold();
      await watch();
      await open(page);
      seen = await view(page);
      check(name + ": loading", isLoading(seen), seen);
      check(name + ": no old error", !(await texts()).some((text) => text.includes("could not be loaded")), await texts());
      reply = answer;
      served = notes;
      release();
      await settled();
      reply = null;
      seen = await view(page);
      check(name + ": result", seen.notice === expected, seen);
    }
    assert(!problems.length, "B10: the loading state is wrong", problems);
    await page.context().close();
    passed("B10-loading-first-load-and-retry");
  }

  // B11. A read that never gets its answer ends with the error text after 30 seconds, whether nothing came or the reply
  // stopped half way, and opening again asks again. After 29 seconds it still loads, so a slow answer is not given up
  // too early. The page's clock is moved on, so nobody waits.
  {
    served = [LATEST];
    const page = await freshPage({ address: "198.51.100.11" });
    const ERROR_TEXT = "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected. Code: CONNECTION_LOST.";
    // Answers with the start of a reply and then nothing more.
    const stalled = http.createServer((request, response) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.write('{"updates": [');
    });
    await new Promise((resolve) => stalled.listen(0, "127.0.0.1", resolve));
    const halfReply = (route) => route.continue({ url: `http://127.0.0.1:${stalled.address().port}/` });
    try {
      await page.clock.install();
      for (const [name, stall] of [["no answer", () => {}], ["half an answer", halfReply]]) {
        await page.route(NOTES_ROUTE, stall);
        const asked = page.waitForRequest(NOTES_ROUTE);
        await page.reload();
        await asked;
        await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionDashboardBusy, null, { timeout: 60000 });
        await open(page);
        let seen = await view(page);
        assert(seen.notice === "Loading updates", `B11: ${name}: the panel is not loading before the limit`, seen);
        await page.clock.fastForward(30000);
        await page.waitForFunction(() => !whatsNewPanel.loading, null, { timeout: 10000 }).catch(() => {});
        seen = await view(page);
        assert(seen.notice === ERROR_TEXT && !seen.dot && !seen.places.length, `B11: ${name}: the panel still waits after 30 seconds`, seen);
        // Asked again with the clock stopped, so the read starts at a known moment and its limit can be timed from there.
        // The clock runs on until it stops and cannot be stopped in its past, so it stops a minute ahead, at once: a step
        // that takes over a minute fails with "Cannot fast-forward to the past". Playwright sets no limit of its own here.
        await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 60000);
        await page.locator("#whatsNewCloseButton").click();
        await open(page);
        await page.clock.fastForward(29000);
        const early = await page.waitForFunction(() => !whatsNewPanel.loading, null, { timeout: 1000 }).then(() => true, () => false);
        seen = await view(page);
        assert(!early && seen.notice === "Loading updates", `B11: ${name}: the panel gave up before 29 seconds`, seen);
        await page.clock.fastForward(1000);
        await page.waitForFunction(() => !whatsNewPanel.loading, null, { timeout: 10000 }).catch(() => {});
        seen = await view(page);
        assert(seen.notice === ERROR_TEXT, `B11: ${name}: the second read still waits after 30 seconds`, seen);
        await page.clock.resume();
        await page.unroute(NOTES_ROUTE, stall);
        await page.locator("#whatsNewCloseButton").click();
        await open(page);
        await page.waitForFunction(() => whatsNewPanel.status === "ready", null, { timeout: 10000 });
        seen = await view(page);
        assert(seen.title === "Updated 10 Dec 2026" && !seen.notice, `B11: ${name}: opening again did not bring the notes`, seen);
      }
    } finally {
      stalled.closeAllConnections();
      stalled.close();
    }
    await page.context().close();
    passed("B11-read-never-answered");
  }

  // B12. Places and changes open and close in place, by pointer and by keyboard, and say so to a screen reader. A change
  // with nothing more to say is plain text. What was opened is closed again the next time the panel opens.
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage({ address: "198.51.100.12" });
    await open(page);
    const placeButton = (id) => page.locator(`#whatsNewPlace-${id}`);
    const icons = await page.evaluate(() => [...document.querySelectorAll(".whats-new-place-icon")].map((icon) => ({ color: getComputedStyle(icon).color, paths: icon.childElementCount, width: icon.getBoundingClientRect().width })));
    assert(icons.length === 3 && icons.every((icon) => icon.paths > 0 && icon.width === 20) && icons[0].color === "rgb(180, 83, 9)"
      && icons.slice(1).every((icon) => icon.color === "rgb(15, 118, 110)"), "B12: a place has no icon, or Check these first is not the amber one", icons);
    await placeButton("everywhere").click();
    let everywhere = (await view(page)).places;
    assert(everywhere.map((one) => one.shown).join() === "false,true,false" && everywhere[1].open === "true", "B12: a press did not open exactly that place", everywhere);
    const spoken = await page.evaluate(() => {
      const button = document.querySelector("#whatsNewPlace-everywhere");
      const region = document.getElementById(button.getAttribute("aria-controls"));
      return { name: button.innerText.replace(/\s+/g, " ").trim(), heading: button.parentElement.tagName, role: region.getAttribute("role"),
        label: region.getAttribute("aria-labelledby"), inside: region.contains(document.querySelector("#whatsNewNote-everywhere-1")),
        liveBody: Boolean(document.querySelector("#whatsNewBody").closest("[aria-live]")), ids: document.querySelectorAll("#whatsNewPanel [id]").length === new Set([...document.querySelectorAll("#whatsNewPanel [id]")].map((node) => node.id)).size };
    });
    assert(spoken.name === "Everywhere 3 changes" && spoken.heading === "H4" && spoken.role === "region" && spoken.label === "whatsNewPlace-everywhere"
      && spoken.inside && !spoken.liveBody && spoken.ids, "B12: a place does not name itself and its changes", spoken);
    const rows = page.locator('[data-whats-new-place="everywhere"] .whats-new-change');
    await rows.nth(2).locator("button").click();
    everywhere = (await view(page)).places[1].changes;
    assert(everywhere.map((one) => one.shown).join() === "false,false,true" && everywhere[2].open === "true" && everywhere[2].note === "Most of all with many quotes.",
      "B12: a press did not open exactly that change's note", everywhere);
    assert(await rows.nth(1).locator("button").count() === 0, "B12: a change with no note is a button");
    await rows.nth(1).click();
    assert(same((await view(page)).places[1].changes, everywhere), "B12: a press on plain text did something");
    // Keyboard: Enter and Space open and close, the focus stays on what was pressed.
    await rows.nth(0).locator("button").focus();
    for (const [key, shown] of [["Enter", true], ["Space", false], ["Space", true], ["Enter", false]]) {
      await page.keyboard.press(key);
      const now = (await view(page)).places[1].changes[0];
      assert(now.shown === shown && now.open === String(shown) && await page.evaluate(() => document.activeElement?.getAttribute("aria-controls")) === "whatsNewNote-everywhere-1",
        `B12: ${key} did not turn the note`, now);
    }
    await page.keyboard.press("Enter");
    const muted = await page.evaluate(() => [".whats-new-before", ".whats-new-note"].map((name) => getComputedStyle(document.querySelector(`#whatsNewNote-everywhere-1${name === ".whats-new-note" ? "" : " " + name}`)).color));
    assert(muted[0] === "rgb(95, 112, 130)" && muted[0] !== muted[1] && (await view(page)).places[1].changes[0].before === "Before: One wrong click cleared the step.", "B12: the Before line is not the muted one", muted);
    await placeButton("everywhere").click();
    assert((await view(page)).places.every((one) => !one.shown && one.open === "false"), "B12: a second press did not close the place");
    await placeButton("start").click();
    await page.keyboard.press("Escape");
    await open(page);
    assert(same((await view(page)).places, closedPlaces(LATEST)), "B12: the panel opened with a place already open", await view(page));
    await page.context().close();
    passed("B12-places-and-changes-open-and-close");
  }

  // B13. An older update's notes are asked for when its line is pressed, and once: loading, then its places; an error
  // says so in the same box and the next press asks again; an answer for another update is refused; an answer that comes
  // after the person went on does not change what they read.
  {
    served = [LATEST, ...OLDER];
    olderReads = [];
    const page = await freshPage({ address: "198.51.100.13" });
    const press = (one) => page.locator(`.whats-new-update[data-whats-new-date="${one.date}"]`).click();
    const settled = (one) => page.waitForFunction((date) => ["ready", "error"].includes(whatsNewPanel.older.get(date)?.status), one.date);
    await open(page);
    await toList(page);
    assert(!olderReads.length, "B13: an older update was asked for before it was pressed", olderReads);
    let release = hold();
    await press(OLDER[0]);
    let seen = await view(page);
    assert(seen.title === "Updated 26 Nov 2026" && seen.summary === "2 changes" && seen.notice === "Loading updates" && !seen.places.length && seen.footer === "Back to the latest",
      "B13: an older update still on its way does not say so", seen);
    // Gone on to another line before the first answer came.
    await toList(page);
    await press(OLDER[1]);
    release();
    await Promise.all([settled(OLDER[0]), settled(OLDER[1])]);
    seen = await view(page);
    assert(seen.title === "Updated 18 Nov 2026" && same(seen.places, closedPlaces(OLDER[1])) && !seen.notice, "B13: a late answer changed what is read", seen);
    await toList(page);
    await press(OLDER[0]);
    seen = await view(page);
    assert(same(seen.places, closedPlaces(OLDER[0])) && same(olderReads, [OLDER[0].date, OLDER[1].date]), "B13: an update already read was asked for again", { seen, olderReads });
    const ERROR_TEXT = "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected.";
    for (const [name, answer, updates, expected] of [
      ["refused", null, null, ERROR_TEXT + " Reference: ERR-0A1B2C3D. Code: INTERNAL_ERROR."],
      ["lost", "dropped", [LATEST, ...OLDER], ERROR_TEXT + " Code: CONNECTION_LOST."],
      ["gone", null, [LATEST], ERROR_TEXT + " Code: NOT_FOUND."],
      ["another update", { status: 200, body: JSON.stringify({ update: OLDER[1] }) }, [LATEST], ERROR_TEXT + " Code: INTERNAL_ERROR."],
      // Not the app's word that the sign-in ended.
      ["a 401 of something else", { status: 401, body: JSON.stringify({ error: "Unauthorized" }) }, [LATEST], ERROR_TEXT + " Code: INTERNAL_ERROR."],
      ["a 401 page", { status: 401, body: "<html><body>Unauthorized</body></html>" }, [LATEST], ERROR_TEXT + " Code: INTERNAL_ERROR."],
    ]) {
      await toList(page);
      reply = answer;
      served = updates;
      await press(OLDER[2]);
      await settled(OLDER[2]);
      seen = await view(page);
      assert(seen.notice === expected && !seen.places.length && seen.title === "Updated 6 Nov 2026", `B13: ${name}: the error is wrong`, seen);
    }
    reply = null;
    served = [LATEST, ...OLDER];
    await toList(page);
    await press(OLDER[2]);
    await page.waitForFunction(() => document.querySelector(".whats-new-place"));
    assert(same((await view(page)).places, closedPlaces(OLDER[2])), "B13: the next press did not bring the update");
    await page.context().close();
    passed("B13-older-update-read-when-pressed");
  }

  // B16. The sign-in ended while the page stayed open: a press on an older update takes staff to the sign-in, from the
  // Dashboard and from a quote, whose work is there again after it. Where the page cannot leave yet it says so, the panel
  // is back at its lines and the next press asks again. The read at the start, which nobody asked for, takes nobody there; a
  // press on the bell after it does.
  // The server itself refuses each read here.
  for (const [index, width] of [1340, 375].entries()) {
    served = [LATEST, ...OLDER];
    const page = await freshPage({ address: `198.51.100.${160 + index}`, device: { viewport: { width, height: 800 } } });
    const at = `B16 ${width}`;
    const press = () => page.locator(`.whats-new-update[data-whats-new-date="${OLDER[0].date}"]`).click();
    // The older updates are in sight, and the sign-in ends as it does after days without use.
    const endedAtTheLines = async () => {
      await open(page);
      await page.locator("#whatsNewViewButton").click();
      await page.unroute(NOTES_ROUTE);
      await page.context().clearCookies();
    };
    const reachesSignIn = async (where) => {
      const there = await page.waitForURL((url) => url.pathname === "/login", { timeout: 15000 }).then(() => true, () => false);
      assert(there, `${at}, ${where}: a press on an older update did not go to the sign-in`, there || await view(page));
    };
    const signInAgain = async () => {
      await stub(page);
      await signIn(page, run.server.baseUrl);
      await ready(page);
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
    };
    await endedAtTheLines();
    await press();
    await reachesSignIn("Dashboard");
    await signInAgain();

    await page.locator("#newQuoteButton").click();
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await page.locator("#knownDetails").fill("Synthetic booth, 6 m x 3 m, typed before the sign-in ended");
    await endedAtTheLines();
    // The browser takes nothing for now, so the page cannot keep the work and stays.
    await page.evaluate(() => {
      const { setItem } = Storage.prototype;
      window.storageWorksAgain = () => { Storage.prototype.setItem = setItem; };
      Storage.prototype.setItem = () => { throw new Error("Synthetic: the browser's storage is full"); };
    });
    await press();
    await page.locator("#stepMessagePopup").waitFor({ state: "visible", timeout: 15000 }).catch(() => {});
    await page.waitForFunction(() => whatsNewPanel.view === "list", null, { timeout: 5000 }).catch(() => {});
    const said = await page.locator("#stepMessagePopup").innerText();
    const seen = await view(page);
    assert(said.includes("Sign in is required.") && said.includes("Code: AUTH_REQUIRED.") && seen.open && seen.title === "Older updates"
      && seen.lines.length === 4 && !seen.notice, `${at}: a page that cannot leave does not say so, or the panel is not back at its lines`, { said, seen });
    result.screenshots["sign-in-ended-" + width] = path.join(run.runRoot, `whats-new-sign-in-ended-${width}.png`);
    await page.screenshot({ path: result.screenshots["sign-in-ended-" + width] });
    await page.evaluate(() => window.storageWorksAgain());
    await press();
    await reachesSignIn("a quote");
    await signInAgain();
    const kept = await page.evaluate(() => ({ view: state.activeAppView, typed: elements.knownDetails.value }));
    assert(kept.view === "quote" && kept.typed === "Synthetic booth, 6 m x 3 m, typed before the sign-in ended", `${at}: the work is not there after the sign-in`, kept);
    await page.context().close();
  }
  {
    const page = await freshPage({ address: "198.51.100.162" });
    const refused = await fetch(run.server.baseUrl + "/api/whats-new"); // without a sign-in: the server's own refusal
    reply = { status: refused.status, body: await refused.text() };
    await page.reload();
    await ready(page);
    assert(new URL(page.url()).pathname === "/" && !await page.evaluate(() => state.authenticationRecoveryRequested),
      "B16: the read at the start went to the sign-in by itself", { url: page.url() });
    // The server's own refusal from here on. A page that cannot leave says so, and its next press on the bell asks again.
    await page.unroute(NOTES_ROUTE);
    reply = null;
    await page.context().clearCookies();
    await page.evaluate(() => {
      const { setItem } = Storage.prototype;
      window.storageWorksAgain = () => { Storage.prototype.setItem = setItem; };
      Storage.prototype.setItem = () => { throw new Error("Synthetic: the browser's storage is full"); };
    });
    await open(page);
    await page.waitForFunction(() => !whatsNewPanel.loading, null, { timeout: 15000 });
    const seen = await view(page);
    const said = await page.locator("#stepMessagePopup").innerText();
    assert(new URL(page.url()).pathname === "/" && seen.notice === "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected. Code: AUTH_REQUIRED."
      && said.includes("Sign in is required."), "B16: after a failed first read, a page that cannot leave does not say so", { url: page.url(), seen, said });
    await page.evaluate(() => window.storageWorksAgain());
    await page.keyboard.press("Escape");
    await open(page).catch(() => {}); // the page may leave while the panel opens
    const there = await page.waitForURL((url) => url.pathname === "/login", { timeout: 15000 }).then(() => true, () => false);
    assert(there, "B16: the bell after a failed first read did not go to the sign-in", there || await view(page));
    await page.context().close();
  }
  passed("B16-sign-in-ended-while-open");

  // B15. Touch only: every press is a tap, as on a real tablet or phone. The panel is under the top bar on a wide screen and a
  // sheet over a dimmed page on a narrow one, up to 880 px. There a tap beside the panel only closes it; on a wide screen the
  // page stays in use, so the tap also presses what it lands on.
  for (const [index, [device, width, height]] of [["tablet", 1024, 768], ["tablet", 768, 1024], ["phone", 375, 812], ["phone", 412, 915]].entries()) {
    served = [LATEST, ...OLDER];
    const page = await freshPage({ address: `198.51.100.${120 + index}`, device: { viewport: { width, height }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 } });
    const bell = page.locator("#whatsNewButton");
    const shown = async (open) => {
      await page.waitForFunction((wanted) => document.querySelector("#whatsNewPanel").hidden !== wanted, open, { timeout: 10000 })
        .catch(() => { throw new Error(`B15 ${device} ${width}: one tap did not ${open ? "open" : "close"} the panel`); });
      if (open) await page.locator("#whatsNewPanel").evaluate((panel) => Promise.all(panel.getAnimations().map((animation) => animation.finished)));
    };
    const tapOpen = async (where) => {
      await bell.tap();
      await shown(true);
      const seen = await page.evaluate(() => {
        const box = (selector) => { const { left, right, top, bottom, width: w, height: h } = document.querySelector(selector).getBoundingClientRect(); return { left, right, top, bottom, w, h }; };
        const backdrop = document.querySelector("#whatsNewBackdrop");
        return { panel: box("#whatsNewPanel"), bell: box("#whatsNewButton"), close: box("#whatsNewCloseButton"), viewport: { w: innerWidth, h: innerHeight },
          dimmed: !backdrop.hidden && getComputedStyle(backdrop).display !== "none", scroll: document.documentElement.scrollWidth - document.documentElement.clientWidth };
      });
      const at = `B15 ${device} ${where}`;
      const narrow = seen.viewport.w <= 880;
      assert(seen.panel.left >= 0 && seen.panel.top >= 0 && seen.panel.right <= seen.viewport.w + 0.5 && seen.panel.bottom <= seen.viewport.h + 0.5 && seen.scroll <= 0,
        `${at}: the open panel does not fit the screen`, seen);
      assert(seen.dimmed === narrow, `${at}: the page is ${narrow ? "not " : ""}dimmed behind the panel`, seen);
      if (narrow) assert([seen.bell, seen.close].every((button) => button.w >= 44 && button.h >= 44), `${at}: the bell or the X is smaller than 44 px`, seen);
      else assert(seen.panel.top >= seen.bell.bottom, `${at}: the panel is not under the top bar`, seen);
    };
    const tapClose = async () => { await page.locator("#whatsNewCloseButton").tap(); await shown(false); };
    assert((await view(page)).dot, `B15 ${device} ${width}: the bell has no dot before the first tap`);
    const tapFooter = async () => { await page.locator("#whatsNewViewButton").tap(); return view(page); };
    await tapOpen(width);
    let seen = await view(page);
    assert(seen.title === "Updated 10 Dec 2026" && same(seen.places, closedPlaces(LATEST)) && !seen.dot, `B15 ${device} ${width}: the first tap does not show the latest update, every place closed, or leaves the dot`, seen);
    await page.locator("#whatsNewPlace-everywhere").tap();
    await page.locator('[data-whats-new-place="everywhere"] .whats-new-change button').first().tap();
    seen = await view(page);
    assert(seen.places.map((one) => one.shown).join() === "false,true,false" && seen.places[1].changes.map((one) => one.shown).join() === "true,false,false",
      `B15 ${device} ${width}: a tap on a place and one on its first change do not open exactly those`, seen);
    seen = await tapFooter();
    assert(seen.open && seen.title === "Older updates" && same(seen.lines, lines([LATEST, ...OLDER], 1)), `B15 ${device} ${width}: a tap on Older updates does not list every update`, seen);
    await page.locator(`.whats-new-update[data-whats-new-date="${OLDER[0].date}"]`).tap();
    await page.waitForFunction(() => document.querySelector(".whats-new-place"));
    seen = await view(page);
    assert(seen.open && seen.title === "Updated 26 Nov 2026" && same(seen.places, closedPlaces(OLDER[0])), `B15 ${device} ${width}: a tap on an older update does not show it`, seen);
    seen = await tapFooter();
    assert(seen.open && seen.title === "Updated 10 Dec 2026", `B15 ${device} ${width}: a tap on Back to the latest does not go back`, seen);
    await tapClose();
    // A tap on a control in sight beside the open panel, under the dimmed page.
    const tapBeside = async (where) => {
      await tapOpen(where);
      const before = await page.evaluate(() => {
        window.pressedBeside = [];
        window.besideListener ||= document.addEventListener("click", (event) => { const control = event.target.closest("button, a, label, input"); if (control) window.pressedBeside.push(control.id || control.textContent.trim()); }, true) || true;
        const tenths = [5, 1, 2, 3, 4, 6, 7, 8, 9];
        for (const control of document.querySelectorAll("button:enabled, a[href], label")) {
          const { left, top, width: w, height: h } = control.getBoundingClientRect();
          for (const at of w && h ? tenths.flatMap((down) => tenths.map((across) => ({ x: left + w * across / 10, y: top + h * down / 10 }))) : []) {
            const under = document.elementsFromPoint(at.x, at.y);
            if (under[0]?.id === "whatsNewBackdrop" && control.contains(under[1])) return { view: state.activeAppView, control: control.id || control.textContent.trim(), at };
          }
        }
        return { view: state.activeAppView, control: "" };
      });
      assert(before.control, `B15 ${device} ${where}: no control is in sight beside the panel to tap on`, before);
      await page.touchscreen.tap(before.at.x, before.at.y);
      await shown(false);
      const after = await page.evaluate(() => ({ view: state.activeAppView, pressed: window.pressedBeside }));
      assert(after.view === before.view && !after.pressed.length, `B15 ${device} ${where}: a tap beside the panel pressed ${before.control} under it`, after);
    };
    const narrow = width <= 880;
    if (narrow) await tapBeside(`${width}, Dashboard`);
    else await tapOpen(width);
    // On a wide screen the panel is still open here, and this one tap closes it too.
    await page.locator("#newQuoteButton").tap();
    await shown(false);
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await page.waitForFunction(() => !appIsBusy(), null, { timeout: 20000 });
    if (narrow) await tapBeside(`${width}, Upload`);
    else { await tapOpen(`${width}, Upload`); await tapClose(); }
    await page.setViewportSize({ width: height, height: width });
    await tapOpen(`${height}, on its side`);
    await tapClose();
    await page.context().close();
  }
  passed("B15-bell-by-touch");

  // B17. One box round one update's places, the latest's and an older one's: every place is in it and nothing else, nothing
  // is wider than the panel, and what the keyboard is on shows its whole ring inside it. The list of updates has no box.
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage({ address: "198.51.100.17" });
    const problems = [];
    const boxed = () => page.evaluate(() => {
      const body = document.querySelector("#whatsNewBody");
      const boxes = [...document.querySelectorAll("#whatsNewPanel .whats-new-places")];
      const places = [...document.querySelectorAll("#whatsNewPanel .whats-new-place")];
      if (boxes.length !== 1) return { boxes: boxes.length, places: places.length };
      const [box] = boxes;
      const style = getComputedStyle(box);
      const probe = document.createElement("i");
      probe.style.color = "var(--line-strong)";
      body.append(probe);
      const line = getComputedStyle(probe).color;
      probe.remove();
      const round = (node) => { const { left, right, top, bottom } = node.getBoundingClientRect(); return { left, right, top, bottom }; };
      const [out, around] = [round(box), round(body)];
      const buttons = places.map((place) => place.querySelector(".whats-new-place-button"));
      const corner = (node, names) => names.map((name) => parseFloat(getComputedStyle(node)[name]));
      return { boxes: 1, places: places.length, inside: places.length === box.children.length && places.every((place) => place.parentElement === box), alone: body.children.length === 1,
        border: ["Top", "Right", "Bottom", "Left"].every((side) => style[`border${side}Width`] === "1px" && style[`border${side}Style`] === "solid" && style[`border${side}Color`] === line),
        radius: parseFloat(style.borderTopLeftRadius), room: [out.left - around.left, around.right - out.right].map(Math.round),
        lines: places.map((place) => getComputedStyle(place).borderBottomWidth),
        corners: [...corner(buttons[0], ["borderTopLeftRadius", "borderTopRightRadius"]), ...corner(buttons.at(-1), ["borderBottomLeftRadius", "borderBottomRightRadius"])],
        out: places.filter((place) => { const at = round(place); return at.left < out.left + 1 || at.right > out.right - 1 || at.top < out.top + 1 || at.bottom > out.bottom - 1 + 0.01; }).length,
        wide: [document.documentElement, ...document.querySelectorAll("#whatsNewPanel, #whatsNewPanel *")].filter((node) => !node.closest("svg, .sr-only") && node.clientWidth && node.scrollWidth > node.clientWidth).map((node) => node.className || node.tagName) };
    });
    const isBoxed = (found, count) => found.boxes === 1 && found.places === count && found.inside && found.alone && found.border && found.radius === 8
      && same(found.room, [16, 16]) && same(found.lines, [...Array(count - 1).fill("1px"), "0px"]) && found.corners.every((radius) => radius === 7) && !found.out && !found.wide.length;
    // By Tab through everything that can be pressed, all of it open: the ring is drawn inside its own button, which lies in the
    // box, and no part of it is scrolled or cut away.
    const rings = async () => {
      await page.evaluate(() => document.querySelectorAll('#whatsNewBody [aria-expanded="false"]').forEach((button) => button.click()));
      await page.locator("#whatsNewCloseButton").focus();
      const count = await page.locator("#whatsNewBody button").count();
      const cut = [];
      for (let at = 0; at < count; at += 1) {
        await page.keyboard.press("Tab");
        const ring = await page.evaluate(() => {
          const button = document.activeElement;
          const [style, at, body] = [getComputedStyle(button), button.getBoundingClientRect(), document.querySelector("#whatsNewBody").getBoundingClientRect()];
          const box = button.closest(".whats-new-places");
          const around = box?.getBoundingClientRect();
          return { id: button.id || button.getAttribute("aria-controls"), drawn: style.outlineStyle === "solid" && style.outlineWidth === "2px" && style.outlineOffset === "-2px",
            inBox: Boolean(box) && getComputedStyle(box).overflow === "visible" && at.left >= around.left + 1 && at.right <= around.right - 1,
            inView: at.top >= body.top - 1 && at.bottom <= body.bottom + 1 };
        });
        if (!ring.drawn || !ring.inBox || !ring.inView) cut.push(ring);
      }
      return { count, cut };
    };
    for (const [width, height] of [[1440, 900], [390, 844], [320, 568]]) {
      await page.setViewportSize({ width, height });
      for (const [name, one] of [["latest", LATEST], ["older", OLDER[0]], ["older with one place", OLDER[1]]]) {
        await open(page);
        if (one !== LATEST) {
          await toList(page);
          const list = await page.evaluate(() => document.querySelectorAll(".whats-new-places").length);
          if (list) problems.push({ width, name: "the list", list });
          await page.locator(`.whats-new-update[data-whats-new-date="${one.date}"]`).click();
          await page.waitForFunction(() => document.querySelector(".whats-new-place"));
        }
        const closed = await boxed();
        if (!isBoxed(closed, one.places.length)) problems.push({ width, name, closed });
        const shot = path.join(run.runRoot, `whats-new-box-${name.replaceAll(" ", "-")}-${width}.png`);
        result.screenshots[`box ${name} ${width}`] = shot;
        await page.screenshot({ path: shot });
        const walked = await rings();
        if (!walked.count || walked.cut.length) problems.push({ width, name, walked });
        const all = await boxed();
        if (all.out || all.wide?.length || !all.inside) problems.push({ width, name, all });
        await page.locator("#whatsNewCloseButton").click();
      }
    }
    assert(!problems.length, "B17: an update's places do not stand in one box", problems);
    await page.context().close();
    passed("B17-one-box-round-an-updates-places");
  }

  // B18. The button at the bottom: Older updates with the mark that points on, on the latest only; Back to the latest with the
  // mark that points back on the list and on an older update, also while that one loads, and it goes to the latest. The focus
  // is at the top of the panel after each press.
  {
    served = [LATEST, ...OLDER];
    const page = await freshPage({ address: "198.51.100.18" });
    const ON = { footer: "Older updates", mark: "whatsNewForwardMark" };
    const BACK = { footer: "Back to the latest", mark: "whatsNewBackMark" };
    const at = async (title, { footer, mark }, where) => {
      const seen = await view(page);
      assert(seen.title === title && seen.footer === footer && seen.mark === mark && await focused(page) === "whatsNewCloseButton", `B18: ${where}`, seen);
    };
    const line = page.locator(`.whats-new-update[data-whats-new-date="${OLDER[0].date}"]`);
    const ways = { pointer: (button) => button.click(), Enter: (button) => button.press("Enter"), Space: (button) => button.press("Space") };
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 844 });
      for (const [way, press] of Object.entries(ways)) {
        const where = `${width} px, ${way}`;
        const button = page.locator("#whatsNewViewButton");
        await open(page);
        await at("Updated 10 Dec 2026", ON, `${where}: the latest`);
        await press(button);
        await at("Older updates", BACK, `${where}: the list`);
        await press(button);
        await at("Updated 10 Dec 2026", ON, `${where}: back from the list`);
        await press(button);
        await press(line);
        await page.waitForFunction(() => document.querySelector(".whats-new-place"));
        await at("Updated 26 Nov 2026", BACK, `${where}: an older update`);
        await press(button);
        await at("Updated 10 Dec 2026", ON, `${where}: back from an older update`);
        assert(same((await view(page)).places, closedPlaces(LATEST)), `B18: ${where}: the latest is not shown after an older update`);
        await page.keyboard.press("Escape");
      }
    }
    await open(page);
    await toList(page);
    const release = hold();
    await page.locator(`.whats-new-update[data-whats-new-date="${OLDER[2].date}"]`).click();
    await at("Updated 6 Nov 2026", BACK, "an older update on its way");
    await page.locator("#whatsNewViewButton").click();
    release();
    await page.waitForFunction((date) => whatsNewPanel.older.get(date)?.status === "ready", OLDER[2].date);
    await at("Updated 10 Dec 2026", ON, "back from an older update on its way, whose answer came later");
    await page.context().close();
    passed("B18-the-way-back-to-the-latest");
  }

  // The real route: the repository's own notes file, read after sign-in, every place and note of every update opened.
  // B14, on the same page with all of it open: nothing scrolls sideways, only the panel's body scrolls, everything to
  // press is at least 44 px high on a phone, and with reduced motion nothing turns.
  {
    const page = await freshPage({ intercept: false, address: "198.51.100.14" });
    const file = JSON.parse(await fs.readFile(path.join(sourceRoot, "webapp/whats_new.json"), "utf8"));
    const shown = async () => (await view(page)).places.map(({ id, changes }) => ({ place: id, changes: changes.map(({ text, note, before }) => ({ text, note, before })) }));
    const written = ({ places }) => places.map(({ place: id, changes }) => ({ place: id, changes: changes.map(({ text, note = "", before = "" }) => ({ text, note, before: before && `Before: ${before}` })) }));
    const openAll = () => page.evaluate(() => document.querySelectorAll('#whatsNewBody [aria-expanded="false"]').forEach((button) => button.click()));
    await open(page);
    if (file.entries.length) {
      assert(same(await shown(), written(file.entries[0])), "the real notes are not every change of the newest entry", await view(page));
      result.screenshots.folds = path.join(run.runRoot, "whats-new-folds-1440.png");
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.screenshot({ path: result.screenshots.folds });
      await openAll();
      const problems = [];
      for (const [width, height] of [[1440, 900], [1280, 800], [1024, 768], [880, 900], [768, 1024], [520, 900], [375, 812]]) {
        await page.setViewportSize({ width, height });
        const found = await page.evaluate(() => {
          const panel = document.querySelector("#whatsNewPanel");
          const body = document.querySelector("#whatsNewBody");
          const wide = [document.documentElement, panel, body, ...body.querySelectorAll("*")].filter((node) => !node.closest("svg, .sr-only") && node.scrollWidth > node.clientWidth && node.clientWidth);
          const scrollers = [...panel.querySelectorAll("*")].filter((node) => ["auto", "scroll"].includes(getComputedStyle(node).overflowY));
          const rect = panel.getBoundingClientRect();
          return { wide: wide.map((node) => node.className || node.tagName), scrollers: scrollers.map((node) => node.id), long: body.scrollHeight > body.clientHeight,
            small: [...panel.querySelectorAll("button")].map((button) => ({ button: button.className, ...button.getBoundingClientRect().toJSON() }))
              .filter(({ width, height }) => width < 44 || height < 44).map(({ button, width, height }) => ({ button, width, height })),
            onScreen: rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight };
        });
        if (found.wide.length || !same(found.scrollers, ["whatsNewBody"]) || !found.long || !found.onScreen || (width <= 880 && found.small.length)) problems.push({ width, ...found });
        if ([1440, 375].includes(width)) {
          result.screenshots["all-open-" + width] = path.join(run.runRoot, `whats-new-all-open-${width}.png`);
          await page.screenshot({ path: result.screenshots["all-open-" + width] });
        }
      }
      const turning = () => page.evaluate(() => parseFloat(getComputedStyle(document.querySelector(".whats-new-chevron")).transitionDuration));
      const moving = await turning();
      await page.emulateMedia({ reducedMotion: "reduce" });
      const still = await turning();
      if (!(moving > 0.1 && still < 0.001)) problems.push({ moving, still });
      assert(!problems.length, "B14: the open panel scrolls sideways, scrolls inside a scroll, has small buttons or moves", problems);
      for (const entry of file.entries.slice(1)) {
        await toList(page);
        await page.locator(`.whats-new-update[data-whats-new-date="${entry.date}"]`).click();
        await page.waitForFunction(() => document.querySelector(".whats-new-place"));
        assert(same(await shown(), written(entry)), "an older real update is not every change of its entry", await view(page));
      }
    } else {
      const seen = await view(page);
      assert(seen.notice.startsWith("No updates yet") && !seen.dot, "the real, empty notes file did not show No updates yet", seen);
    }
    await page.context().close();
    passed("B14-everything-open-fits");
    passed("real-route-repository-file");
  }

  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
