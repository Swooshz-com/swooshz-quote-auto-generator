// What's new in the top bar (#198): the bell, its New dot, the panel and the full changelog, as staff see them in the
// internal password mode live runs. The notes come from a route stub with synthetic text, plus one read of the real
// /api/whats-new. Covers B1 to B9 of the plan: first visit, a newer note, Full changelog, no notes, a failed read,
// note text that looks like markup, keyboard and click-outside closing, the top bar at six widths and at every width from 300
// to 1340 px in both views, blocked storage. B10: notes still loading, on first load and on retry. B11: a read that is never answered.
// B12: the bell and the panel by touch, on two tablets and two phones, upright and on their side.
// Synthetic data, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const sourceRoot = fileURLToPath(new URL("..", import.meta.url));
const run = new SyntheticQuoteRun("whats-new");
const result = { cases: [], screenshots: {} };
const passed = (id) => result.cases.push({ id, result: "PASS" });

const note = (date, title, points) => ({ date, title, points });
const OLDER = [
  note("2026-11-26", "Booth size from Known details", ["Type the booth size in Known details and the analysis offers to apply it."]),
  note("2026-11-18", "Quote Basis group blocks", ["Quote Basis groups related lines into blocks."]),
  note("2026-11-06", "Faster quote list", ["The quote list opens faster."]),
];
const LATEST = note("2026-12-10", "Safer saving and clearer messages", ["Reset Draft asks before it clears a step.", "Problems with a step show in one message."]);
const NEWER = note("2026-12-20", "Clearer quote list", ["The quote list shows who saved each quote."]);
const MARKUP = note("2026-12-12", "<script>window.whatsNewInjected = 1</script> & \"quotes\"", ["<img src=x onerror=\"window.whatsNewInjected = 2\"> & 'single' \"double\""]);

// The notes the stubbed route answers with; null answers a failed read with a support reference. A reply, when set,
// is answered exactly as given instead (status and raw body).
let served = { entries: [LATEST, ...OLDER] };
let reply = null;
// While held, the route keeps every read waiting; release() lets them answer with what is served by then.
let held = null;
let reads = 0;
const hold = () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  held = gate;
  return () => { held = null; release(); };
};
const stub = (page) => page.route("**/api/whats-new", async (route) => {
  reads += 1;
  if (held) await held;
  if (reply === "dropped") return route.abort("connectionreset");
  if (reply) return route.fulfill({ status: reply.status, contentType: "application/json", body: reply.body });
  if (served) return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(served) });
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
    cards: [...panel.querySelectorAll(".whats-new-entry")].map((card) => ({
      date: card.querySelector("time").getAttribute("datetime"), isNew: card.classList.contains("is-new"),
      badge: Boolean(card.querySelector(".whats-new-badge")), title: card.querySelector("h4").textContent,
      points: [...card.querySelectorAll("li")].map((item) => item.textContent),
    })),
    rows: [...panel.querySelectorAll(".whats-new-row")].map((row) => row.dataset.whatsNewDate),
    notice: panel.querySelector(".whats-new-empty")?.textContent || "",
    seen: (() => { try { return localStorage.getItem("swooshz_whats_new_seen_v1"); } catch { return "blocked"; } })(),
  };
});

const open = async (page) => {
  await page.locator("#whatsNewButton").click();
  await page.waitForFunction(() => !document.querySelector("#whatsNewPanel").hidden);
  // Screenshots and boxes after the panel's short fade-in.
  await page.locator("#whatsNewPanel").evaluate((panel) => Promise.all(panel.getAnimations().map((animation) => animation.finished)));
};

try {
  await run.start({ raw: {} });

  // B1. First visit with notes: the dot and its name; opening marks the newest New and clears the dot, also after a reload.
  {
    served = { entries: [LATEST, ...OLDER] };
    const page = await freshPage();
    let seen = await view(page);
    assert(seen.dot && seen.name === "What's new, new update" && !seen.open && seen.expanded === "false", "B1: first visit has no dot", seen);
    assert(await page.locator("#whatsNewButton").getAttribute("title") === "What's new", "B1: the bell has no tooltip");
    await open(page);
    seen = await view(page);
    assert(seen.open && seen.expanded === "true" && seen.title === "Updated 10 Dec 2026" && seen.summary === "1 update since your last visit."
      && seen.cards.length === 1 && seen.cards[0].isNew && seen.cards[0].badge && seen.cards[0].date === LATEST.date
      && JSON.stringify(seen.cards[0].points) === JSON.stringify(LATEST.points)
      && JSON.stringify(seen.rows) === JSON.stringify([OLDER[0].date, OLDER[1].date]) && seen.footer === "Full changelog ›",
    "B1: the open panel is not the latest note marked New with two older rows", seen);
    assert(!seen.dot && seen.name === "What's new" && seen.seen === LATEST.date, "B1: opening did not clear the dot", seen);
    assert(await page.evaluate(() => document.activeElement?.id) === "whatsNewCloseButton", "B1: opening did not move focus into the panel");
    await page.reload();
    await ready(page);
    seen = await view(page);
    assert(!seen.dot && seen.name === "What's new", "B1: the dot came back after a reload", seen);
    await page.context().close();
    passed("B1-first-visit-dot-new-and-seen");

    // B2. A newer note: the dot returns; only notes newer than the last seen are New, and the count says so.
    const again = await freshPage({ init: () => {
      // Once only: a later reload keeps what the page itself wrote.
      if (!localStorage.getItem("swooshz_whats_new_seen_v1")) localStorage.setItem("swooshz_whats_new_seen_v1", "2026-11-18");
    } });
    seen = await view(again);
    assert(seen.dot && seen.name === "What's new, new update", "B2: newer notes did not show the dot", seen);
    await open(again);
    seen = await view(again);
    assert(seen.summary === "2 updates since your last visit." && seen.cards.length === 2 && seen.cards.every((card) => card.isNew && card.badge)
      && seen.cards.map((card) => card.date).join() === [LATEST.date, OLDER[0].date].join()
      && JSON.stringify(seen.rows) === JSON.stringify([OLDER[1].date, OLDER[2].date]),
    "B2: the New notes are not exactly those newer than the last seen", seen);
    await again.locator("#whatsNewCloseButton").click();
    served = { entries: [NEWER, LATEST, ...OLDER] };
    await again.reload();
    await ready(again);
    seen = await view(again);
    assert(seen.dot && seen.name === "What's new, new update", "B2: a newer note did not bring the dot back", seen);
    await open(again);
    seen = await view(again);
    assert(seen.title === "Updated 20 Dec 2026" && seen.summary === "1 update since your last visit." && seen.cards.length === 1
      && seen.cards[0].date === NEWER.date && seen.cards[0].isNew, "B2: more than the newest note is New", seen);

    // B3. Full changelog: every note newest first in the same panel; Back to latest returns; an older row opens it too.
    await again.locator("#whatsNewViewButton").click();
    seen = await view(again);
    assert(seen.open && seen.title === "Full changelog" && seen.summary === "Every update, newest first."
      && seen.cards.map((card) => card.date).join() === [NEWER, LATEST, ...OLDER].map((entry) => entry.date).join()
      && seen.cards.filter((card) => card.isNew).length === 1 && seen.cards[0].isNew && seen.rows.length === 0
      && seen.footer === "‹ Back to latest", "B3: the full changelog is not every note newest first", seen);
    assert(await again.locator(".whats-new-panel").count() === 1 && await again.locator('[aria-modal="true"]:visible').count() === 0,
      "B3: the full changelog opened a second dialog");
    await again.locator("#whatsNewViewButton").click();
    seen = await view(again);
    assert(seen.title === "Updated 20 Dec 2026" && seen.footer === "Full changelog ›" && seen.rows.length === 2, "B3: Back to latest did not return", seen);
    await again.locator(`.whats-new-row[data-whats-new-date="${OLDER[0].date}"]`).click();
    seen = await view(again);
    assert(seen.title === "Full changelog" && await again.evaluate(() => document.activeElement?.id) === "whatsNewViewButton",
      "B3: an older row did not open the full changelog", seen);
    await again.context().close();
    passed("B2-newer-note-dot-returns-only-newer-are-new");
    passed("B3-full-changelog-and-back");
  }

  // B4. No notes: "No updates yet", no dot, no footer. B5. A failed read: the same layout says the updates could not be
  // loaded, with its support reference; no dot; the rest of the app still works.
  {
    served = { entries: [] };
    const page = await freshPage();
    let seen = await view(page);
    assert(!seen.dot && seen.name === "What's new", "B4: an empty list shows the dot", seen);
    await open(page);
    seen = await view(page);
    assert(seen.title === "What's new" && !seen.summary && !seen.footer && seen.cards.length === 0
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
    assert(seen.title === "What's new" && !seen.summary && !seen.footer && seen.cards.length === 0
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
    served = { entries: [LATEST] };
    await open(failed);
    await failed.waitForFunction(() => whatsNewPanel.status === "ready");
    seen = await view(failed);
    assert(seen.title === "Updated 10 Dec 2026" && seen.cards.length === 1, "B5: opening again did not try again", seen);
    await failed.locator("#whatsNewCloseButton").click();
    passed("B5-failed-read-same-layout-as-empty");

    // B5 wrong shape, on the same page (sign-ins are limited to 10 a minute per client). A list that is not in the
    // expected shape shows the error state, never part of a list: each bad list also carries a good note newer than
    // the one just seen, so a reader that dropped only the bad entry, or stopped at it, would show a card and the dot.
    // Only a well-formed ERR- reference is ever shown.
    const list = (entries) => ({ status: 200, body: JSON.stringify({ entries }) });
    const ERROR_TEXT = "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected. Code: INTERNAL_ERROR.";
    const cases = [
      ["bad month", list([NEWER, note("2026-13-01", "Bad month", ["A point."])])],
      ["bad day", list([NEWER, note("2026-11-32", "Bad day", ["A point."])])],
      ["date not text", list([NEWER, { date: 20261101, title: "Number date", points: ["A point."] }])],
      ["blank title", list([NEWER, note("2026-11-01", "   ", ["A point."])])],
      ["title not text", list([NEWER, { date: "2026-11-01", title: ["Listed title"], points: ["A point."] }])],
      ["number point", list([NEWER, note("2026-11-01", "Number point", ["A point.", 3])])],
      ["points not a list", list([NEWER, { date: "2026-11-01", title: "Points as text", points: "A point." }])],
      ["no points", list([NEWER, { date: "2026-11-01", title: "No points" }])],
      ["null entry", list([NEWER, null])],
      ["entry not an object", list([NEWER, "2026-11-01 Text entry"])],
      ["entries as text", { status: 200, body: JSON.stringify({ entries: JSON.stringify([NEWER]) }) }],
      ["no entries key", { status: 200, body: JSON.stringify({ notes: [NEWER] }) }],
      ["bare list", { status: 200, body: JSON.stringify([NEWER]) }],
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
      if (status !== "error" || seen.title !== "What's new" || seen.summary || seen.footer || seen.cards.length || seen.rows.length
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
    served = { entries: [MARKUP, LATEST] };
    const page = await freshPage();
    await open(page);
    const seen = await view(page);
    assert(seen.cards[0].title === MARKUP.title && seen.cards[0].points[0] === MARKUP.points[0], "B6: note text did not show as text", seen);
    const injected = await page.evaluate(() => ({ flag: window.whatsNewInjected ?? null,
      nodes: document.querySelectorAll("#whatsNewPanel script, #whatsNewPanel img").length }));
    assert(injected.flag === null && injected.nodes === 0, "B6: note text became markup", injected);
    await page.context().close();
    passed("B6-markup-shows-as-text");
  }

  // B7. Keyboard and pointer: Tab reaches every control with a visible focus ring; Escape closes only the panel and
  // gives the bell its focus back; a click outside closes it; it does not open over an open dialog; a dialog opened over
  // it closes first on Escape.
  {
    served = { entries: [LATEST, ...OLDER] };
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
    const order = ["#whatsNewCloseButton", `.whats-new-row[data-whats-new-date="${OLDER[0].date}"]`, `.whats-new-row[data-whats-new-date="${OLDER[1].date}"]`, "#whatsNewViewButton"];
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
      // Delete with a quote selected on the Dashboard: the real way in by keyboard.
      { dialog: "quoteSessionDeleteModal", show: () => page.keyboard.press("Delete") },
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
    served = { entries: [LATEST, ...OLDER] };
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
        const spot = { x: 12, y: height - 12 };
        const hit = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.id || "", spot);
        assert(hit === "whatsNewBackdrop", `B8 ${width}: a tap beside the sheet reaches the page underneath`, { hit });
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
    served = { entries: [LATEST, ...OLDER] };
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
    served = { entries: [LATEST, ...OLDER] };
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
    assert(seen.open && seen.cards.length === 1 && seen.cards[0].isNew && !seen.dot, "B9: blocked storage broke the panel", seen);
    await page.context().close();
    passed("B9-blocked-storage");
  }

  // B10. A slow reply: the panel says "Loading updates" with the app's typing dots, in the "No updates yet" box, on
  // first load and on a retry, and gives way to whatever the read brings. It never covers notes already shown.
  {
    served = { entries: [] };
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
      const group = document.querySelector("#whatsNewBody .basis-chat-typing-dots");
      return group && { hidden: group.getAttribute("aria-hidden"), live: Boolean(group.closest('[aria-live="polite"]')),
        nestedLive: document.querySelectorAll("#whatsNewBody [aria-live], #whatsNewBody [role=status], #whatsNewBody [aria-busy=true]").length,
        dots: [...group.children].map((dot) => {
          const style = getComputedStyle(dot);
          return { shown: dot.getBoundingClientRect().width > 0, name: style.animationName, count: style.animationIterationCount, seconds: parseFloat(style.animationDuration) };
        }) };
    });
    // Every text the panel's body shows from now on, one per change.
    const watch = () => page.evaluate(() => {
      const body = document.querySelector("#whatsNewBody");
      window.whatsNewTexts = [];
      window.whatsNewWatch?.disconnect();
      window.whatsNewWatch = new MutationObserver(() => window.whatsNewTexts.push(body.textContent));
      window.whatsNewWatch.observe(body, { childList: true, subtree: true, characterData: true });
    });
    const texts = () => page.evaluate(() => window.whatsNewTexts);
    const settled = () => page.waitForFunction(() => !whatsNewPanel.loading && ["ready", "error"].includes(whatsNewPanel.status));
    const closeIt = () => page.locator("#whatsNewCloseButton").click();
    const isLoading = (seen) => seen.open && seen.notice === LOADING && seen.title === "What's new" && !seen.summary && !seen.footer
      && !seen.cards.length && !seen.rows.length && !seen.dot && seen.name === "What's new";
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

    // First load, slow: loading, the same after closing and opening again, then the notes, still marked New.
    let release = await reloadHeld();
    served = { entries: [LATEST, ...OLDER] };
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
    check("notes replace loading", seen.title === "Updated 10 Dec 2026" && seen.cards.length === 1 && seen.cards[0].isNew && !seen.notice
      && seen.footer === "Full changelog ›", seen);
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
    check("notes stay while read again", seen.title === "Full changelog" && seen.cards.length === 4 && !seen.notice, seen);
    release();
    await again;
    check("no loading over notes", !(await texts()).some((text) => text.includes(LOADING)), await texts());

    // Closed while loading: the reply lands unseen (the dot shows for a newer note), and opening shows the notes at once.
    release = await reloadHeld();
    served = { entries: [NEWER, LATEST] };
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
    check("opened after a closed load", seen.title === "Updated 20 Dec 2026" && seen.cards.length === 1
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
      ["retry, no notes", null, { entries: [] }, "No updates yetChanges show here after each update to the app."],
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
    served = { entries: [LATEST] };
    const page = await freshPage({ address: "198.51.100.11" });
    const ERROR_TEXT = "Updates could not be loaded.Close this and try again in a moment. Your quotes are not affected. Code: CONNECTION_LOST.";
    // Answers with the start of a reply and then nothing more.
    const stalled = http.createServer((request, response) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.write('{"entries": [');
    });
    await new Promise((resolve) => stalled.listen(0, "127.0.0.1", resolve));
    const halfReply = (route) => route.continue({ url: `http://127.0.0.1:${stalled.address().port}/` });
    try {
      await page.clock.install();
      for (const [name, stall] of [["no answer", () => {}], ["half an answer", halfReply]]) {
        await page.route("**/api/whats-new", stall);
        const asked = page.waitForRequest("**/api/whats-new");
        await page.reload();
        await asked;
        await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionDashboardBusy, null, { timeout: 60000 });
        await open(page);
        let seen = await view(page);
        assert(seen.notice === "Loading updates", `B11: ${name}: the panel is not loading before the limit`, seen);
        await page.clock.fastForward(30000);
        await page.waitForFunction(() => !whatsNewPanel.loading, null, { timeout: 10000 }).catch(() => {});
        seen = await view(page);
        assert(seen.notice === ERROR_TEXT && !seen.dot && !seen.cards.length, `B11: ${name}: the panel still waits after 30 seconds`, seen);
        // Asked again with the clock stopped, so the read starts at a known moment and its limit can be timed from there.
        await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1000);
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
        await page.unroute("**/api/whats-new", stall);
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

  // B12. Touch only: every press is a tap, as on a real tablet or phone. The panel is under the top bar on a wide screen and a
  // sheet over a dimmed page on a narrow one, up to 880 px. There a tap beside the panel only closes it; on a wide screen the
  // page stays in use, so the tap also presses what it lands on.
  for (const [index, [device, width, height]] of [["tablet", 1024, 768], ["tablet", 768, 1024], ["phone", 375, 812], ["phone", 412, 915]].entries()) {
    served = { entries: [LATEST, ...OLDER] };
    const page = await freshPage({ address: `198.51.100.${120 + index}`, device: { viewport: { width, height }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 } });
    const bell = page.locator("#whatsNewButton");
    const shown = async (open) => {
      await page.waitForFunction((wanted) => document.querySelector("#whatsNewPanel").hidden !== wanted, open, { timeout: 10000 })
        .catch(() => { throw new Error(`B12 ${device} ${width}: one tap did not ${open ? "open" : "close"} the panel`); });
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
      const at = `B12 ${device} ${where}`;
      const narrow = seen.viewport.w <= 880;
      assert(seen.panel.left >= 0 && seen.panel.top >= 0 && seen.panel.right <= seen.viewport.w + 0.5 && seen.panel.bottom <= seen.viewport.h + 0.5 && seen.scroll <= 0,
        `${at}: the open panel does not fit the screen`, seen);
      assert(seen.dimmed === narrow, `${at}: the page is ${narrow ? "not " : ""}dimmed behind the panel`, seen);
      if (narrow) assert([seen.bell, seen.close].every((button) => button.w >= 44 && button.h >= 44), `${at}: the bell or the X is smaller than 44 px`, seen);
      else assert(seen.panel.top >= seen.bell.bottom, `${at}: the panel is not under the top bar`, seen);
    };
    const tapClose = async () => { await page.locator("#whatsNewCloseButton").tap(); await shown(false); };
    assert((await view(page)).dot, `B12 ${device} ${width}: the bell has no dot before the first tap`);
    await tapOpen(width);
    let seen = await view(page);
    assert(seen.title === "Updated 10 Dec 2026" && seen.cards.length === 1 && !seen.dot, `B12 ${device} ${width}: the first tap does not show the latest update, or leaves the dot`, seen);
    await page.locator("#whatsNewViewButton").tap();
    seen = await view(page);
    assert(seen.open && seen.title === "Full changelog" && await page.locator("#whatsNewPanel").getByText("Every update, newest first.", { exact: true }).isVisible(),
      `B12 ${device} ${width}: a tap on Full changelog does not show every update`, seen);
    await page.locator("#whatsNewViewButton").tap();
    seen = await view(page);
    assert(seen.open && seen.title === "Updated 10 Dec 2026", `B12 ${device} ${width}: a tap on Back to latest does not go back`, seen);
    await tapClose();
    // A tap on a control in sight beside the open panel, under the dimmed page. A phone's sheet may leave only a strip of the
    // page without one; the tap then lands on that strip.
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
        return { view: state.activeAppView, control: "", at: { x: innerWidth / 2, y: innerHeight - 4 } };
      });
      assert(before.control || device === "phone", `B12 ${device} ${where}: no control is in sight beside the panel to tap on`, before);
      await page.touchscreen.tap(before.at.x, before.at.y);
      await shown(false);
      const after = await page.evaluate(() => ({ view: state.activeAppView, pressed: window.pressedBeside }));
      assert(after.view === before.view && !after.pressed.length, `B12 ${device} ${where}: a tap beside the panel pressed ${before.control || "something"} under it`, after);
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
  passed("B12-bell-by-touch");

  // The real route: the repository's own notes file, read after sign-in.
  {
    const page = await freshPage({ intercept: false });
    const file = JSON.parse(await fs.readFile(path.join(sourceRoot, "webapp/whats_new.json"), "utf8"));
    await open(page);
    const seen = await view(page);
    if (file.entries.length) {
      assert(seen.cards.length >= 1 && seen.cards[0].date === file.entries[0].date, "the real notes did not show", seen);
    } else {
      assert(seen.notice.startsWith("No updates yet") && !seen.dot, "the real, empty notes file did not show No updates yet", seen);
    }
    await page.context().close();
    passed("real-route-repository-file");
  }

  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
