// A long quote, as staff see it (#445): every row and price is kept through Confirm, lines X'd and ticked back in, one or all of
// them at once, a reopen and Duplicate, and staff read no refusal. The Excel and PDF of a longer one: tests/test_long_quotes.py.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const run = new SyntheticQuoteRun("long-quote");
const staff = new OutputStaff(run);
const { idle, toOutput } = staff;
const seconds = {};
const timed = async (name, step) => {
  const start = Date.now();
  await step();
  seconds[name] = Math.round((Date.now() - start) / 100) / 10;
};

// Over every count a request or a saved quote used to be held to: 100 new matches, 200 rows and 400 prices.
const LINES = Array.from({ length: 450 }, (_, index) => ({ id: "many-" + index, text: "Synthetic carpet tile flooring across the full booth footprint, part " + (index + 1),
  quantity: index + 1, unit: "sqm", pricing_keyword: "synthetic-floors-synthetic-carpet-tile" }));
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "section-0", title: "Synthetic Floors", lines: LINES.map((line) => ({ ...line, tag: "Include", confidence_pct: 95 })) }],
  line_items: LINES.map(({ id, text, ...line }) => ({ ...line, source_basis_line_id: id, section: "Synthetic Floors", description: text })),
} };
const LATE = LINES.at(-1).id;

const whole = async (page, where, without = []) => {
  const { output } = await staff.quoteOnScreen(page);
  const wrong = LINES.filter(({ id, quantity }) => (without.includes(id) ? output[id]
    : output[id]?.[1] !== "catalog" || output[id][2] !== 14.4 || output[id][3] !== quantity)).map(({ id }) => id);
  assert(!wrong.length, where + " has lost rows or prices", { rows: Object.keys(output).length, wrong: wrong.length, first: wrong[0] });
};
const tickAll = async (page, action) => {
  await page.locator(`#basisReviewSurface [data-basis-section="section-0"][data-basis-section-action="${action}"]`).first().click();
  await idle(page);
};

// A key typed in Customer or Quote Company keeps the change at once, writes the browser copy once and reads no row for Output,
// whose buttons and status are not on these steps: each of those takes longer with every line of the quote.
const typedAtOnce = async (page, box) => {
  const typed = await page.evaluate((box) => {
    const count = { copies: 0, rowsRead: 0 }, own = {}, element = document.querySelector(box), setItem = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) { count.copies += key === tabRecordKey(QUOTE_SESSION_STORAGE_KEY); return setItem.call(this, key, value); };
    for (const name of ["matchSummaryStats", "outputRowsValid"]) {
      own[name] = window[name];
      window[name] = (...rows) => { count.rowsRead++; return own[name](...rows); };
    }
    try {
      element.focus();
      if (element.isContentEditable) getSelection().selectAllChildren(element); else element.select();
      document.execCommand("insertText", false, "Typed in " + box);
    } finally {
      Object.assign(window, own);
      Storage.prototype.setItem = setItem;
    }
    return { ...count, kept: (localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "").includes("Typed in " + box), waits: quoteSessionDraftSaveTimer !== null };
  }, box);
  same(typed, { copies: 1, rowsRead: 0, kept: true, waits: true }, "a key in " + box + " does needless work on a long quote, or is not kept");
};

async function kept() {
  await run.start({ ...scenario, basis_chat_reply: true });
  const page = await run.signedInPage();
  const refused = [];
  page.on("response", (response) => { if (response.status() >= 400 && response.url().includes("/api/")) refused.push(response.status() + " " + response.url()); });
  await timed("quote basis", () => run.buildToBasis(page));
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  await timed("tick all", () => tickAll(page, "Include"));
  await timed("confirm", () => toOutput(page));
  await whole(page, "Output after Confirm");

  await run.openPanel(page, "customer");
  await typedAtOnce(page, "#clientNameEditor");
  await typedAtOnce(page, "#showName");
  await run.nextStep(page, "#quoteCompanyPanel");
  await typedAtOnce(page, "#companySignatoryEditor");
  await run.nextStep(page, "#outputSidePanel");
  assert((await page.locator("#outputStatusPill").textContent()) === "Ready", "Output does not say that it is ready");

  // One late line X'd, confirmed out and ticked back in.
  await run.openPanel(page, "basis");
  await timed("x one", async () => { await run.tag(page, LATE, "Exclude"); await toOutput(page); });
  await whole(page, "Output without one line", [LATE]);
  await run.openPanel(page, "basis");
  await timed("tick one", async () => { await run.tag(page, LATE, "Include"); await toOutput(page); });
  await whole(page, "Output with the line ticked back in");

  // Then all of them at once: Confirm asks for all their prices again.
  await run.openPanel(page, "basis");
  await timed("x all", async () => { await tickAll(page, "Exclude"); await toOutput(page); });
  await whole(page, "Output without the lines", LINES.map(({ id }) => id));
  await run.openPanel(page, "basis");
  await timed("tick all back", async () => { await tickAll(page, "Include"); await toOutput(page); });
  await whole(page, "Output with every line ticked back in");

  await timed("dashboard", () => staff.toDashboard(page));
  await timed("reopen", () => run.openDashboardQuote(page, sourceId));
  await whole(page, "the reopened quote");
  let copyId;
  await timed("duplicate", async () => { copyId = await staff.duplicate(page, sourceId); });
  await run.openDashboardQuote(page, copyId);
  await whole(page, "the copy");
  // Re changes the size of a line of a quote this long, keeping its words, and one Confirm gives its price.
  await run.openPanel(page, "basis");
  await timed("re", async () => {
    const text = await page.evaluate((id) => state.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === id).text, LATE);
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text, tag: null, quantity: 460, unit: "sqm" }));
    await page.locator(`#basisReviewSurface li[data-basis-key="${LATE}"] .basis-line-tool`).click();
    await page.locator("#basisChatPrompt").fill("Make it 460 sqm");
    await page.locator("#basisChatSendButton").click();
    await page.locator("#basisChatApplyButton:not([disabled])").waitFor({ state: "visible", timeout: 60000 });
    await page.locator("#basisChatApplyButton").click();
    await toOutput(page);
  });
  const { output } = await staff.quoteOnScreen(page);
  assert(output[LATE]?.[1] === "catalog" && output[LATE][2] === 14.4 && output[LATE][3] === 460, "Re's change is not in Output with its price", output[LATE]);
  assert(!refused.length, "staff's work was refused", refused);
  return { rows: await page.evaluate(() => state.outputRows.length), seconds };
}

// A quote over the size one can hold: staff read why every time, nothing looks saved, and they can shorten it here.
const TOO_LONG_WORDS = "This quote is too long to save: its Quote Basis is over the size one quote can hold. Split it into two quotes.";
const TOO_LONG = "Quote could not be saved. " + TOO_LONG_WORDS;
// Each line a price list with this many alike items is asked about holds them all as choices.
const CHOICES = Array.from({ length: 40 }, (_, n) => { const name = "lounge stool " + (n + 1) + " inch"; return {
  category_order: 1, item_order: 100 + n, section: "Synthetic Floors", default_quantity: 1, default_quote_amount: 13 + n, internal_cost: 10,
  gst_multiplier: 1, markup_multiplier: 1.3, remarks: [name], extra_values: [], id: "synthetic-floors-lounge-stool-" + n, description: "nos. " + name,
  unit_hint: "nos", aliases: ["nos. " + name, name], sale_unit_price: 13 + n, match_terms: ["synthetic floors", name], object_families: [] }; });
const stools = (count) => Array.from({ length: count }, (_, n) => ({ id: "stool-" + n, text: "Lounge stool for guests, part " + (n + 1), quantity: 1, unit: "nos" }));
const analysisOf = (lines) => ({ raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "section-0", title: "Synthetic Floors", lines: lines.map((line) => ({ ...line, tag: "Review", confidence_pct: 95 })) }],
  line_items: lines.map(({ id, text, ...line }) => ({ ...line, source_basis_line_id: id, section: "Synthetic Floors", description: text })),
} });
const onPage = (page) => page.evaluate(() => {
  const shown = (element) => (element && element.offsetParent !== null ? element.innerText : "");
  const lines = state.quoteBasisSections.flatMap((section) => section.lines || []);
  return { step: state.activeSidePanel, lines: lines.length, ticked: lines.filter((line) => line.tag === "Include").length,
    running: shown(document.querySelector("#quoteBasisPanel")).includes("AI analysis running"),
    dialog: elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.textContent + ": " + elements.excelGeneratingMessage.textContent,
    popup: elements.stepMessagePopup.hidden ? "" : elements.stepMessagePopupMessages.textContent, upload: elements.imageUploadStatus.textContent,
    off: ["backToDashboardButton", "sideNextButton", "resetQuoteBasisButton"].filter((name) => elements[name].disabled) };
});
// The dialog staff read, closed by them.
const readDialog = async (page, when) => {
  await page.waitForFunction(() => !appIsBusy() && !elements.excelGeneratingModal.hidden && !elements.excelGeneratingActions.hidden, null, { timeout: 60000 })
    .catch(async () => assert(false, "staff read nothing " + when, await onPage(page)));
  const seen = await onPage(page);
  assert(seen.dialog.startsWith("Quote not saved: " + TOO_LONG) && !seen.running && !seen.off.length && !seen.upload.includes("too long"),
    "staff do not read why " + when, seen);
  await page.locator("#excelGeneratingCloseButton").click();
  return seen;
};
const savedLines = async (page) => {
  const saved = (await run.record(await page.evaluate(() => state.quoteSessionId))).draft_state;
  const lines = (saved.quoteBasisSections || []).flatMap((section) => section.lines);
  return { lines: lines.length, ticked: lines.filter((line) => line.tag === "Include").length };
};
const same = (actual, expected, what) => assert(JSON.stringify(actual) === JSON.stringify(expected), what, { actual, expected });
const confirmSays = async (page, when) => {
  await page.locator("#sideNextButton").click();
  await page.waitForFunction(() => !appIsBusy() && !elements.stepMessagePopup.hidden, null, { timeout: 60000 })
    .catch(async () => assert(false, "Confirm says nothing " + when, await onPage(page)));
  const seen = await onPage(page);
  assert(seen.popup.includes(TOO_LONG) && seen.step === "basis", "Confirm does not say why " + when, seen);
  await page.locator("#stepMessagePopupClose").click();
};
const analyse = async (page) => {
  await run.buildToBasis(page, { startAnalysis: false });
  await page.locator("#analysisConfirmStartButton").click();
  await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 30000 });
  await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 90000 });
};

// Re says why it cannot change a line, and the page is free again.
const reSays = async (page, lineId, why) => {
  await page.locator(`#basisReviewSurface li[data-basis-key="${lineId}"] .basis-line-tool`).click();
  await page.locator("#basisChatPrompt").fill("Make it blue");
  await page.locator("#basisChatSendButton").click();
  await page.waitForFunction((why) => !appIsBusy() && elements.basisChatMessages.textContent.includes(why), why, { timeout: 20000 })
    .catch(async () => assert(false, "Re does not say why", await page.evaluate(() => [appIsBusy(), elements.basisChatMessages.textContent.slice(-300)])));
  await page.locator("#basisChatCloseButton").click();
};
// Logout says why too, before anything is signed out or lost (#209).
const logoutSays = async (page) => {
  const logout = new LogoutPage(page);
  const asked = await logout.press();
  assert(logout.asks(asked, "Your last changes to this quote are not saved and will be lost.", TOO_LONG + " Code: NEEDS_INPUT."), "Logout does not say why", asked);
  return logout;
};

// The analysis itself is over the limit: its lines are shown, and choosing their prices makes the quote short enough.
async function analysed() {
  await run.start(analysisOf(stools(360)), { catalogueItems: CHOICES });
  const page = await run.signedInPage();
  await analyse(page);
  const shown = await readDialog(page, "after the analysis");
  assert(shown.lines === 363, "the analysis is not shown", shown);
  same(await savedLines(page), { lines: 0, ticked: 0 }, "the refused analysis was saved");

  await page.reload();
  await page.waitForFunction(() => !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
  const refreshed = await readDialog(page, "after a refresh");
  assert(refreshed.lines === 363 && refreshed.step === "basis", "a refresh lost the analysis", refreshed);
  await reSays(page, "stool-0", "This quote is too long to save");
  await page.locator("#backToDashboardButton").click();
  await readDialog(page, "at Back to Dashboard");
  assert(await page.evaluate(() => state.activeAppView === "quote"), "Back to Dashboard left work that is not saved");
  const logout = await logoutSays(page);
  await logout.cancel();
  const kept = { ...await logout.stays(), lines: (await onPage(page)).lines };
  assert(kept.signedIn && kept.view === "quote" && !kept.busy && !kept.dialog && kept.lines === 363, "Cancel at Logout lost the quote", kept);

  for (let index = 0; await page.evaluate(() => quoteBasisIsTooLong(state.quoteBasisSections)); index++) {
    assert(index < 20, "choosing prices does not make the quote short enough", index);
    await (await run.basisControl(page, "stool-" + index, '[data-basis-possible-match-index="0"]')).click();
    await idle(page);
  }
  assert(!(await onPage(page)).dialog, "a quote that fits still reads as refused", await onPage(page));
  await tickAll(page, "Include");
  await toOutput(page);
  const shorter = await onPage(page);
  assert(shorter.step === "output" && !shorter.dialog && !shorter.popup.includes("too long") && !shorter.upload.includes("too long"),
    "the shorter quote still reads as refused", shorter);
  same((await savedLines(page)).lines, 363, "the shorter quote was not saved");
  return { lines: shown.lines };
}

const tickPart = async (page, part) => {
  await page.locator(`#basisReviewSurface [data-basis-section="bespoke-works-${part}"][data-basis-section-action="Include"]`).last().click();
  await idle(page);
};

// The analysis fits and is saved; staff's ticks take it over the limit. Reset Draft gives the quote that fits back.
async function ticked() {
  // Wording fills it, in three parts as one part holds 256 KiB: under 1,000 bytes are left, and the ticks of one part add 1,440.
  const murals = (part) => Array.from({ length: 90 }, (_, n) => ({ id: "mural-" + part + "-" + n, section: "Bespoke Works " + part, quantity: 1, unit: "nos",
    text: ("Hand painted synthetic mural, part " + (n + 1) + ", " + "synthetic wording ".repeat(110)).slice(0, 1901) }));
  const parts = ["A", "B", "C"].map((part) => ({ id: "bespoke-works-" + part.toLowerCase(), title: "Bespoke Works " + part, lines: murals(part) }));
  const analysis = analysisOf([{ id: "tile-0", text: "Synthetic carpet tile flooring", quantity: 36, unit: "sqm", pricing_keyword: "synthetic-floors-synthetic-carpet-tile" }]);
  analysis.raw.quote_basis_sections.push(...parts.map(({ lines, ...part }) => ({ ...part, lines: lines.map(({ section, ...line }) => ({ ...line, tag: "Review", confidence_pct: 95 })) })));
  analysis.raw.line_items.push(...parts.flatMap(({ lines }) => lines.map(({ id, text, ...line }) => ({ ...line, source_basis_line_id: id, description: text }))));
  await run.start(analysis);
  const page = await run.signedInPage();
  await analyse(page);
  await idle(page);
  const before = await onPage(page);
  assert(!before.dialog && !before.popup, "an analysis that fits is refused", before);
  const fits = await savedLines(page);
  assert(fits.lines === before.lines && !fits.ticked, "the analysis was not saved", { before, fits });
  await tickPart(page, "a");
  await readDialog(page, "after the ticks");
  same(await savedLines(page), fits, "refused ticks were saved");
  await run.openPanel(page, "images");
  await readDialog(page, "at a change of step");
  await run.openPanel(page, "basis");
  await readDialog(page, "back at Quote Basis");
  await tickPart(page, "b");
  await tickPart(page, "c");
  await run.tickOpenLines(page);
  await confirmSays(page, "with the ticks");
  same(await savedLines(page), fits, "a refused Confirm was saved");

  await page.locator("#resetQuoteBasisButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await idle(page);
  await staff.toDashboard(page);

  // The server finds a copy too long: Duplicate says so, and leaves no copy behind.
  const answer = { status: "blocked", errors: [TOO_LONG_WORDS], limit_message: TOO_LONG_WORDS, reason_code: "quote_too_long", error_code: "NEEDS_INPUT" };
  await page.route("**/api/quote-sessions", (route) => (route.request().method() === "POST" ? route.fulfill({ status: 413, json: answer }) : route.fallback()));
  const sourceId = await page.locator("#dashboardSessionsList [data-quote-session-id]").first().getAttribute("data-quote-session-id");
  await page.locator(`#dashboardSessionsList [data-quote-session-id="${sourceId}"]`).click();
  await page.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]`).click();
  await page.waitForFunction(() => state.quoteSessionRestoreError && !appIsBusy() && !state.quoteSessionRestoreBusy, null, { timeout: 90000 });
  const copy = await page.evaluate(() => ({ error: state.quoteSessionRestoreError, shown: document.body.innerText.includes(state.quoteSessionRestoreError), open: state.quoteSessionId, lines: state.quoteBasisSections.length }));
  assert(copy.error.includes(TOO_LONG) && copy.shown && copy.open !== sourceId && !copy.lines, "Duplicate does not say why", copy);
  return { lines: before.lines };
}

// Too much wording, which the server counts: the Upload step, about files, does not say it.
async function worded() {
  await run.start(analysisOf(Array.from({ length: 140 }, (_, n) => ({ id: "tile-" + n, text: "Synthetic carpet tile flooring, part " + (n + 1) + ", " + "synthetic wording ".repeat(105).trim(),
    quantity: 1, unit: "sqm", pricing_keyword: "synthetic-floors-synthetic-carpet-tile" }))));
  const page = await run.signedInPage();
  await analyse(page);
  await readDialog(page, "after the analysis");
  await run.openPanel(page, "images");
  await readDialog(page, "at a change of step");
  assert(!(await onPage(page)).upload.includes("too long"), "the Upload step says it");
  await (await logoutSays(page)).anyway();
  return {};
}

try {
  run.finish(await { kept, analysed, ticked, worded }[process.argv[2] || "kept"]());
} catch (error) {
  console.error(JSON.stringify(seconds));
  run.fail(error);
} finally {
  await run.close();
}
