// Two browsers on one quote (#209): a save the server refuses because the other browser saved first is never silent and
// never throws work away. On every path (an Output price, a step tab, the Dashboard, an analysis that finishes after the
// other browser saved) the second browser shows "Quote not saved" at once, keeps its work on the page and offers "Save as
// a new quote" and "Reopen". Saving as a new quote keeps the work under a new quote and shows its reference; the first
// quote stays exactly as the other browser saved it. The same dialog tells a tab whose Excel a newer one stopped (#209).
// A page with nothing unsaved never shows it: with a row in Output that has no price yet, a refresh opens the newest quote (#334).
// Synthetic data and the mock AI only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow } from "./lib/quote-flow-steps.mjs";
import { signIn } from "./internal-password-browser-test.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const run = new SyntheticQuoteRun("stale-quote-saves");
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const lines = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos" },
].map((line) => ({ ...line, keyword: slug(line.section) + "-" + slug(line.text.replace(/^(?:sqm|nos\.) /, "")) }));
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(lines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };
const result = {};
const CONFLICT = /changed in another tab or session\. Reopen it to see the latest version, or save your work as a new quote/;

const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
// The one dialog staff see: its title, words and which buttons it shows.
const dialog = (page) => page.evaluate(() => {
  const modal = document.querySelector("#excelGeneratingModal");
  if (!modal || modal.hidden || !modal.classList.contains("is-open")) return null;
  const shown = (id) => { const button = document.getElementById(id); return Boolean(button && !button.hidden && button.getClientRects().length); };
  return {
    title: document.querySelector("#excelGeneratingTitle").innerText.trim(),
    message: document.querySelector("#excelGeneratingMessage").innerText.trim(),
    saveAsNew: shown("saveAsNewQuoteButton"), reopen: shown("reopenQuoteButton"), close: shown("excelGeneratingCloseButton"),
    order: [...document.querySelectorAll("#excelGeneratingActions > button")].filter((button) => !button.hidden).map((button) => button.id),
  };
});
const conflictShown = async (page, where) => {
  await page.waitForFunction(() => document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Quote not saved"
    && document.querySelector("#excelGeneratingModal")?.classList.contains("is-open"), null, { timeout: 15000 })
    .catch(() => {});
  const shown = await dialog(page);
  assert(shown?.title === "Quote not saved" && CONFLICT.test(shown.message) && shown.saveAsNew && shown.reopen && shown.close,
    `${where}: the second browser was not told at once, with Save as a new quote and Reopen`, shown);
  assert(JSON.stringify(shown.order) === JSON.stringify(["excelGeneratingCloseButton", "reopenQuoteButton", "saveAsNewQuoteButton"]),
    `${where}: the dialog's buttons are not Close, Reopen, then Save as a new quote`, shown.order);
  return shown;
};
const price = (page, lineId) => page.evaluate((id) => effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === id)), lineId);
const savedPrice = async (sessionId, lineId) => {
  const row = (await run.record(sessionId)).draft_state.outputRows.find((entry) => entry.source_basis_line_id === lineId);
  return Number(row?.unit_price_override ?? row?.effective_unit_price ?? NaN);
};
const editPrice = async (page, lineId, value) => {
  const index = await page.evaluate((id) => state.outputRows.findIndex((row) => row.source_basis_line_id === id), lineId);
  assert(index >= 0, "no Output row to price", lineId);
  await page.locator(`tr[data-output-row="${index}"] [data-output-edit-field="unit_price_override"]`).click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill(String(value));
  await editor.press("Enter");
};
// The other browser opens the quote from its Dashboard, as staff do.
const openOnOtherBrowser = async (page, sessionId) => {
  if (await page.evaluate(() => state.activeAppView) !== "dashboard") {
    await idle(page);
    await page.locator("#backToDashboardButton").click();
  }
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await page.evaluate(() => loadQuoteDashboard());
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
  await run.openDashboardQuote(page, sessionId);
};
// Holds this browser's quote saves until the returned release() is called, so a step action happens while its change
// is still on its way to the server.
const holdSaves = async (page) => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const pending = [];
  const handler = (route) => {
    const handled = (async () => {
      if (route.request().method() === "POST") await gate;
      await route.continue();
    })();
    pending.push(handled);
    return handled;
  };
  await page.route("**/api/quote-sessions", handler);
  return async () => {
    release();
    await Promise.all(pending);
    await page.unroute("**/api/quote-sessions", handler);
  };
};
// The session ends (its cookie is gone) and staff sign in again in the same browser: the held quote stays open and the
// dialog says so at once, instead of a quiet return to the Dashboard where Modify would load the server copy over it.
const signInAgain = async (page, where) => {
  await page.context().clearCookies();
  await signIn(page, run.server.baseUrl);
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
  return conflictShown(page, where);
};
const saveAsNew = async (page, sourceId, { typedTax = false } = {}) => {
  await page.locator("#saveAsNewQuoteButton").click();
  await page.waitForFunction((id) => document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Saved as a new quote"
    && state.quoteSessionId && state.quoteSessionId !== id && !appIsBusy(), sourceId, { timeout: 90000 });
  await idle(page);
  const view = await page.evaluate(() => ({ session: state.quoteSessionId, version: state.pricingDraftVersion, view: state.activeAppView,
    panel: state.activeSidePanel }));
  const shown = await dialog(page);
  const reference = view.session.slice(0, 8).toUpperCase();
  assert(shown && shown.message.includes(`Ref ${reference}`) && /other quote was not changed/.test(shown.message) && !shown.saveAsNew && !shown.reopen,
    "the new quote's reference was not shown", { shown, view });
  // Staff are asked to check a tax they typed, and only then.
  assert(shown.message.includes("Check the quote's commercial details first.") === typedTax, "the new quote asks wrongly about a typed tax", { typedTax, shown });
  assert(view.view === "quote" && typeof view.version === "string" && view.version.length === 64, "the new quote did not open saved", view);
  await page.locator("#excelGeneratingCloseButton").click();
  return view;
};

try {
  await run.start(scenario);
  const first = await run.signedInPage();
  const second = await run.signedInPage();

  // 1. Output price. The first browser finishes a quote; both open it at Output. The first browser prices the
  // carpet at 20 and saves; the second, still on the version it opened, prices it at 30.
  await run.buildToBasis(second);
  await run.tickOpenLines(second);
  await run.confirm(second);
  await second.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(second);
  const quoteId = await second.evaluate(() => state.quoteSessionId);
  await openOnOtherBrowser(first, quoteId);
  await editPrice(first, "carpet", 20);
  await idle(first);
  assert(await savedPrice(quoteId, "carpet") === 20, "the first browser's price was not saved");
  const firstSave = JSON.stringify(await run.record(quoteId));
  const refused = [];
  second.on("response", (response) => {
    if (new URL(response.url()).pathname === "/api/quote-sessions" && response.request().method() === "POST" && response.status() === 409) refused.push(response.url());
  });
  await editPrice(second, "carpet", 30);
  const outputConflict = await conflictShown(second, "Output price");
  assert(refused.length >= 1, "the server did not refuse the stale save");
  assert(JSON.stringify(await run.record(quoteId)) === firstSave, "the refused save changed the first browser's quote");
  assert(await price(second, "carpet") === 30, "the second browser lost its price");
  for (const [width, height] of [[1440, 900], [375, 812]]) {
    await second.setViewportSize({ width, height });
    await second.screenshot({ path: path.join(run.runRoot, `quote-not-saved-${width}.png`) });
  }
  await second.setViewportSize({ width: 1280, height: 900 });
  // Closed, then an ordinary refresh: the same quote opens by itself with this browser's own price, and the dialog says
  // again that it is not saved. The first browser's refresh still shows its own.
  await second.locator("#excelGeneratingCloseButton").click();
  const refresh = async (page) => {
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
    return page.evaluate(() => ({ view: state.activeAppView, session: state.quoteSessionId, step: state.activeSidePanel }));
  };
  const afterRefresh = await refresh(second);
  const toldAgain = await conflictShown(second, "a refresh after Close");
  assert(toldAgain.message.includes("Reopen drops the changes on this page. Save as a new quote keeps them and leaves the other quote as it is."),
    "after a refresh the dialog does not say what each button does", toldAgain);
  const carpetShown = (page) => page.evaluate(() => document.querySelector(`tr[data-output-row="${state.outputRows.findIndex((row) => row.source_basis_line_id === "carpet")}"] [data-output-price-entry="quote"] .output-cell-text`)?.innerText.trim());
  assert(afterRefresh.view === "quote" && afterRefresh.session === quoteId && afterRefresh.step === "output" && await carpetShown(second) === "30.00",
    "a refresh after Close lost the work this page could not save", { ...afterRefresh, carpet: await carpetShown(second) });
  const firstRefreshed = await refresh(first);
  assert(firstRefreshed.session === quoteId && await carpetShown(first) === "20.00" && !(await dialog(first)) && JSON.stringify(await run.record(quoteId)) === firstSave,
    "the first browser's refresh does not show its own price", { ...firstRefreshed, carpet: await carpetShown(first) });
  // Closing the dialog keeps the work on the page: another price and a step tab stay on it, and every way off the
  // quote (Back to Dashboard, the brand, Logout) asks again instead of leaving the work behind.
  await second.locator("#excelGeneratingCloseButton").click();
  await editPrice(second, "spotlight", 444);
  await idle(second);
  await run.openPanel(second, "quote_company");
  await run.openPanel(second, "output");
  const exits = [];
  for (const [exit, selector] of [["Back to Dashboard", "#backToDashboardButton"], ["the brand", "#topbarBrandButton"], ["Logout", "#topbarLogoutLink"]]) {
    await second.locator(selector).click();
    if (exit === "Logout") {
      // Logout asks in its own window, so staff can always log out; Cancel gives the two ways to keep the work.
      await second.waitForFunction(() => document.activeElement?.id === "cancelResetDraftButton", null, { timeout: 15000 });
      const asked = await second.evaluate(() => ({ title: elements.resetDraftConfirmTitle.textContent, reason: elements.resetDraftConfirmDetail.textContent,
        button: elements.confirmResetDraftButton.textContent, dialog: !elements.excelGeneratingModal.hidden }));
      assert(asked.title === "Log out and lose this work?" && CONFLICT.test(asked.reason) && asked.button === "Log out anyway" && !asked.dialog,
        "Logout did not ask about the work this page could not save", asked);
      await second.locator("#cancelResetDraftButton").click();
    }
    await conflictShown(second, exit);
    const stayed = await second.evaluate(() => ({ view: state.activeAppView, session: state.quoteSessionId, signedIn: state.authenticated,
      carpet: effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === "carpet")),
      spotlight: effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === "spotlight")) }));
    assert(stayed.view === "quote" && stayed.session === quoteId && stayed.signedIn && stayed.carpet === 30 && stayed.spotlight === 444,
      `${exit} left the work this page could not save`, stayed);
    exits.push(exit);
    await second.locator("#excelGeneratingCloseButton").click();
  }
  assert(JSON.stringify(await run.record(quoteId)) === firstSave, "the held work reached the first browser's quote");
  await signInAgain(second, "a new sign-in");
  const signedIn = await second.evaluate(() => ({ view: state.activeAppView, session: state.quoteSessionId, version: state.pricingDraftVersion,
    carpet: effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === "carpet")),
    spotlight: effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === "spotlight")) }));
  assert(signedIn.view === "quote" && signedIn.session === quoteId && signedIn.version === false && signedIn.carpet === 30
    && signedIn.spotlight === 444, "a new sign-in left the work this page could not save", signedIn);
  exits.push("a new sign-in");
  await second.locator("#excelGeneratingCloseButton").click();
  await second.locator("#backToDashboardButton").click();
  await conflictShown(second, "Back to Dashboard, again");
  const outputCopy = await saveAsNew(second, quoteId);
  assert(await savedPrice(outputCopy.session, "carpet") === 30 && await price(second, "carpet") === 30
    && await savedPrice(outputCopy.session, "spotlight") === 444 && await price(second, "spotlight") === 444,
    "the new quote does not hold the second browser's prices", { saved: await savedPrice(outputCopy.session, "carpet") });
  assert(JSON.stringify(await run.record(quoteId)) === firstSave, "saving as a new quote changed the first browser's quote");
  // Modify of the new quote from the Dashboard keeps the work.
  await idle(second);
  await second.locator("#backToDashboardButton").click();
  await second.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await run.openDashboardQuote(second, outputCopy.session);
  assert(await price(second, "carpet") === 30 && await price(second, "spotlight") === 444, "Modify of the new quote lost the work",
    { carpet: await price(second, "carpet"), spotlight: await price(second, "spotlight") });
  result.outputPrice = { quote: quoteId, copy: outputCopy.session, panel: outputCopy.panel, dialog: outputConflict.title, refused: refused.length, exits };

  // 2. Unchanged quote (#517). Both browsers open the quote; the second moves through step tabs and back to the
  // Dashboard without changing anything. Nothing is sent, the stored quote and its version stay, and the first
  // browser's next price then saves with no "Quote not saved". After a reopen a real change still saves once: a price
  // without the reference files, an added file with them.
  await openOnOtherBrowser(first, quoteId);
  await openOnOtherBrowser(second, quoteId);
  const opened = JSON.stringify(await run.record(quoteId));
  const sent = [];
  const recordSave = (request) => {
    if (new URL(request.url()).pathname === "/api/quote-sessions" && request.method() === "POST") sent.push(request.postDataJSON());
  };
  second.on("request", recordSave);
  for (const panel of ["quote_company", "basis", "output"]) await run.openPanel(second, panel);
  await idle(second);
  await second.locator("#backToDashboardButton").click();
  await second.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  assert(sent.length === 0, "a step tab or Back to Dashboard saved the unchanged quote again", sent.length);
  assert(JSON.stringify(await run.record(quoteId)) === opened, "the unchanged quote's stored record or version changed");
  await editPrice(first, "carpet", 25);
  await idle(first);
  assert(await savedPrice(quoteId, "carpet") === 25 && !(await dialog(first)), "the first browser's price did not save after the other browser's step tabs",
    await dialog(first));
  await run.openDashboardQuote(second, quoteId);
  await idle(second);
  await editPrice(second, "carpet", 26);
  await idle(second);
  assert(sent.length === 1 && sent[0].draft_files === undefined && await savedPrice(quoteId, "carpet") === 26,
    "a price after a reopen did not save once without the reference files", { saves: sent.length, files: sent[0]?.draft_files?.length });
  const filesBefore = await second.evaluate(() => state.images.length);
  await second.locator("#imageInput").setInputFiles({ name: "stale-quote-saves-added.png", mimeType: "image/png", buffer: await run.png(second, 320, 240) });
  await second.waitForFunction((count) => state.images.length === count + 1, filesBefore, { timeout: 30000 });
  await run.openPanel(second, "quote_company");
  await idle(second);
  const fileSave = sent.at(-1);
  assert(sent.length === 2 && fileSave.draft_files?.some((file) => file.name === "stale-quote-saves-added.png"),
    "an added reference file after a reopen was not saved with the files", { saves: sent.length, files: fileSave?.draft_files?.map((file) => file.name) });
  second.off("request", recordSave);
  result.unchanged = { quote: quoteId, sentWhileUnchanged: 0, savesAfterChanges: sent.length };

  // 3. Step tab. Both browsers on the same version again; the first saves a new price, then the second changes a
  // Quote Company field and moves to another step at once. Reopen then shows the first browser's quote.
  await openOnOtherBrowser(second, quoteId);
  await run.openPanel(second, "quote_company");
  await openOnOtherBrowser(first, quoteId);
  await editPrice(first, "carpet", 21);
  await idle(first);
  const tabSave = JSON.stringify(await run.record(quoteId));
  let releaseSaves = await holdSaves(second);
  await second.locator("#companyTitleEditor").fill("Synthetic Second Browser Title");
  await second.locator('button[data-side-panel="basis"]').first().click();
  await second.waitForFunction(() => state.activeSidePanel === "basis", null, { timeout: 10000 });
  await releaseSaves();
  await conflictShown(second, "step tab");
  assert(JSON.stringify(await run.record(quoteId)) === tabSave, "the step tab's save changed the first browser's quote");
  await second.locator("#reopenQuoteButton").click();
  await second.waitForFunction(() => !appIsBusy() && !state.quoteSessionRestoreBusy && typeof state.pricingDraftVersion === "string"
    && state.pricingDraftVersion.length === 64, null, { timeout: 30000 });
  const reopened = await second.evaluate(() => ({ session: state.quoteSessionId, title: elements.companyTitle.value,
    dialog: document.querySelector("#excelGeneratingModal")?.classList.contains("is-open") === true }));
  assert(reopened.session === quoteId && !reopened.dialog && reopened.title !== "Synthetic Second Browser Title" && await price(second, "carpet") === 21,
    "Reopen did not show the first browser's quote", reopened);
  assert(JSON.stringify(await run.record(quoteId)) === tabSave, "Reopen changed the quote");
  result.stepTab = { quote: quoteId, reopened: reopened.session };

  // 4. Dashboard. The first browser saves again; the second changes a field and goes back to the Dashboard. It stays
  // on the quote with the dialog, and its work is saved as a new quote.
  await run.openPanel(second, "quote_company");
  await openOnOtherBrowser(first, quoteId);
  await editPrice(first, "carpet", 22);
  await idle(first);
  const dashboardSave = JSON.stringify(await run.record(quoteId));
  releaseSaves = await holdSaves(second);
  await second.locator("#companyTitleEditor").fill("Synthetic Dashboard Title");
  await second.locator("#backToDashboardButton").click();
  await second.waitForFunction(() => state.quoteSessionDashboardBusy, null, { timeout: 10000 });
  await releaseSaves();
  await conflictShown(second, "Dashboard");
  assert(await second.evaluate(() => state.activeAppView) === "quote", "the second browser left its work for the Dashboard");
  assert(JSON.stringify(await run.record(quoteId)) === dashboardSave, "the Dashboard's save changed the first browser's quote");
  // The reference's tax changed meanwhile: the new quote, like any copy, has the reference's tax as it is now.
  const pack = await first.evaluate(() => state.pricingReferenceId);
  const referenceFile = path.join(run.dirs.pricing, pack, "reference.json");
  const reference = JSON.parse(await fs.readFile(referenceFile, "utf8"));
  await fs.writeFile(referenceFile, JSON.stringify({ ...reference, tax: { ...reference.tax, rate: 0.1 } }));
  // With the pricing references not read there is no new quote, and the dialog still offers it.
  await second.route("**/api/profiles", (route) => route.fulfill({ status: 502, contentType: "text/html", body: "Bad gateway" }));
  await second.locator("#saveAsNewQuoteButton").click();
  await second.waitForFunction(() => !appIsBusy() && /pricing references could not be read/.test(document.querySelector("#excelGeneratingMessage").innerText), null, { timeout: 60000 });
  const unread = await dialog(second);
  assert(unread.title === "Quote not saved" && /Code: PRICING_REFERENCE_UNAVAILABLE\.$/.test(unread.message) && unread.saveAsNew && unread.reopen
    && await second.evaluate(() => state.quoteSessionId) === quoteId, "the new quote was made without the pricing references", unread);
  await second.unroute("**/api/profiles");
  const dashboardCopy = await saveAsNew(second, quoteId);
  const copiedDetails = (await run.record(dashboardCopy.session)).draft_state.quoteDetails;
  assert(copiedDetails?.signature?.company_title === "Synthetic Dashboard Title", "the new quote does not hold the second browser's change", copiedDetails?.signature);
  assert(copiedDetails.tax?.rate === 0.1, "the new quote keeps the reference's old tax", copiedDetails.tax);
  assert(JSON.stringify(await run.record(quoteId)) === dashboardSave, "saving as a new quote changed the first browser's quote");
  result.dashboard = { quote: quoteId, copy: dashboardCopy.session };

  // 5. Analysis. The second browser starts an analysis on a new quote; while it runs, the first browser opens that
  // quote and saves a change. The finished analysis is kept: refused, shown, and saved as a new quote, which Confirm
  // then prices. The first browser's quote never gets the analysis.
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const holdPoll = async (route) => {
    if (route.request().method() === "GET") await gate;
    await route.continue();
  };
  await second.locator("#backToDashboardButton").click();
  await second.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await run.buildToBasis(second, { startAnalysis: false, atUpload: async () => {
    await second.locator("#quoteTaxRate").fill("8");
    await second.locator("#quoteTaxRate").press("Tab");
  } });
  await second.route("**/api/jobs/*", holdPoll);
  await second.locator("#analysisConfirmStartButton").click();
  await second.waitForFunction(() => state.isAnalysisRunning && state.activeJob?.phase === "running", null, { timeout: 30000 });
  const analysedId = await second.evaluate(() => state.quoteSessionId);
  await openOnOtherBrowser(first, analysedId);
  await run.openPanel(first, "images");
  await first.locator("#knownDetails").fill("Synthetic first browser details");
  await first.locator("#knownDetails").blur();
  await idle(first);
  const analysisSave = JSON.stringify(await run.record(analysedId));
  assert(JSON.parse(analysisSave).draft_state.quoteDetails.project.known_details === "Synthetic first browser details", "the first browser's change was not saved");
  release();
  await second.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 90000 });
  await conflictShown(second, "analysis");
  // A held analysis is never left behind either: after Close, Back to Dashboard asks again and the result stays.
  await second.locator("#excelGeneratingCloseButton").click();
  await second.locator("#backToDashboardButton").click();
  await conflictShown(second, "analysis, Back to Dashboard");
  assert(await second.evaluate(() => state.activeAppView) === "quote", "Back to Dashboard left the held analysis");
  await second.unroute("**/api/jobs/*", holdPoll);
  const lineIds = lines.map((line) => line.id).sort();
  const analysedLines = (sections) => (sections || []).flatMap((section) => section.lines || []).map((line) => line.id).filter((id) => lineIds.includes(id)).sort();
  const analysed = analysedLines(await second.evaluate(() => state.quoteBasisSections));
  assert(JSON.stringify(analysed) === JSON.stringify(lineIds), "the finished analysis was dropped from the page", analysed);
  const untouched = JSON.parse(await JSON.stringify(await run.record(analysedId)));
  assert(JSON.stringify(untouched) === analysisSave && !(untouched.draft_state.quoteBasisSections || []).length,
    "the finished analysis was written over the first browser's quote");
  // A new sign-in keeps the held analysis open and says so at once.
  await second.locator("#excelGeneratingCloseButton").click();
  await signInAgain(second, "analysis, a new sign-in");
  const afterSignIn = await second.evaluate(() => ({ view: state.activeAppView, session: state.quoteSessionId, sections: state.quoteBasisSections }));
  assert(afterSignIn.view === "quote" && afterSignIn.session === analysedId
    && JSON.stringify(analysedLines(afterSignIn.sections)) === JSON.stringify(lineIds), "a new sign-in left the held analysis",
  { view: afterSignIn.view, lines: analysedLines(afterSignIn.sections) });
  const analysisCopy = await saveAsNew(second, analysedId, { typedTax: true });
  const copied = (await run.record(analysisCopy.session)).draft_state;
  const copiedLines = analysedLines(copied.quoteBasisSections);
  assert(JSON.stringify(copiedLines) === JSON.stringify(analysed) && analysisCopy.panel === "basis",
    "the new quote does not hold the finished analysis at Quote Basis", { copiedLines, panel: analysisCopy.panel });
  // Nothing is lost: Confirm prices the copy's catalogue lines for itself.
  await run.tickOpenLines(second);
  await run.confirm(second);
  await second.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(second);
  const priced = await second.evaluate((ids) => state.outputRows.filter((row) => ids.includes(row.source_basis_line_id))
    .map((row) => [row.source_basis_line_id, row.pricing_authority?.variant, effectiveOutputUnitPrice(row)]), lines.map((line) => line.id));
  assert(priced.length === lines.length && priced.every(([, variant, unit]) => variant === "catalog" && unit > 0), "Confirm did not price the copy", priced);
  assert(JSON.stringify(await run.record(analysedId)) === analysisSave, "the first browser's quote changed");
  result.analysis = { quote: analysedId, copy: analysisCopy.session, lines: copiedLines, priced: priced.length };

  // 6. Excel started in two tabs of one browser on one quote, the later one while the first still runs. Only the later
  // tab gets the file; the first says why it has none and offers the same three buttons. Reopen gives the quote with its
  // Excel, and Save as a new quote keeps the first tab's work under a quote of its own.
  const tab = await run.signedInPage({ address: "198.51.100.6" });
  const later = await tab.context().newPage();
  later.on("pageerror", (error) => run.pageErrors.push(error.message));
  await later.goto(run.server.baseUrl);
  await later.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await run.buildToBasis(tab);
  await run.tickOpenLines(tab);
  await run.confirm(tab);
  await tab.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(tab);
  const sharedId = await tab.evaluate(() => state.quoteSessionId);
  const files = new Map([[tab, []], [later, []]]);
  for (const [page, got] of files) page.on("download", (file) => got.push(file));
  const holdFile = path.join(run.runRoot, "hold-excel");
  const waitingRuns = async (count) => {
    for (const limit = Date.now() + 60000; Date.now() < limit;) {
      if ((await fs.readFile(holdFile, "utf8")).split("waiting").length > count) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    throw new Error(`the server never made Excel ${count}`);
  };
  // Both runs wait on the server with their files made; then both go on.
  const excelInBothTabs = async () => {
    for (const got of files.values()) got.length = 0;
    await openOnOtherBrowser(later, sharedId);
    for (const page of files.keys()) await run.openPanel(page, "output");
    await idle(later);
    await fs.writeFile(holdFile, "");
    await tab.locator("#sideDownloadButton").click();
    await waitingRuns(1);
    await later.locator("#sideDownloadButton").click();
    await waitingRuns(2);
    const downloaded = later.waitForEvent("download", { timeout: 90000 });
    await fs.rm(holdFile);
    const file = await downloaded;
    await idle(later);
    await tab.waitForFunction(() => !appIsBusy() && document.querySelector("#excelGeneratingTitle").innerText.trim() === "Excel stopped", null, { timeout: 60000 }).catch(() => {});
    const stopped = await dialog(tab);
    assert(stopped?.title === "Excel stopped"
      && stopped.message === "A newer Excel for this quote was started in another tab or session. Reopen the quote to get it. Code: STATE_CONFLICT.",
    "the tab whose Excel was stopped does not say why", stopped);
    assert(JSON.stringify(stopped.order) === JSON.stringify(["excelGeneratingCloseButton", "reopenQuoteButton", "saveAsNewQuoteButton"]),
      "the stopped Excel's dialog does not offer Close, Reopen, then Save as a new quote", stopped);
    const laterDialog = await dialog(later);
    assert(files.get(tab).length === 0 && files.get(later).length === 1 && file.suggestedFilename() === "quotation.xlsx" && !laterDialog,
      "the later tab alone should get the Excel, with nothing said", { first: files.get(tab).length, later: files.get(later).length, laterDialog });
    await new QuoteFlow(run, later).checkExcelIsOutput(await fs.readFile(await file.path()));
  };
  await excelInBothTabs();
  for (const [width, height] of [[1440, 900], [375, 812]]) {
    await tab.setViewportSize({ width, height });
    await tab.screenshot({ path: path.join(run.runRoot, `excel-stopped-${width}.png`) });
    // Each button is on the screen with nothing over it.
    const unusable = await tab.evaluate(() => [...document.querySelectorAll("#excelGeneratingActions > button")].filter((button) => !button.hidden).filter((button) => {
      const box = button.getBoundingClientRect();
      const inside = box.width > 0 && box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight;
      return button.disabled || !inside || !button.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2));
    }).map((button) => button.innerText));
    assert(!unusable.length, `a button of the stopped Excel's dialog cannot be pressed at ${width} px`, unusable);
  }
  await tab.setViewportSize({ width: 1280, height: 900 });
  await tab.locator("#reopenQuoteButton").click();
  await tab.waitForFunction(() => !appIsBusy() && !state.quoteSessionRestoreBusy && document.querySelector("#excelGeneratingModal").hidden, null, { timeout: 60000 });
  assert(await tab.evaluate(() => state.quoteSessionId) === sharedId && !(await dialog(tab)), "Reopen after a stopped Excel does not open the quote without a message", await dialog(tab));
  await run.openPanel(tab, "output");
  const reopenedFlow = new QuoteFlow(run, tab);
  await reopenedFlow.checkExcelIsOutput(await reopenedFlow.excel());
  // Again, on a new price so that both tabs need a new Excel; this time the first tab's work becomes a new quote.
  await editPrice(tab, "carpet", 23);
  await idle(tab);
  await excelInBothTabs();
  const newest = JSON.stringify(await run.record(sharedId));
  const rowsStopped = (await reopenedFlow.output()).rows;
  const stoppedCopy = await saveAsNew(tab, sharedId);
  await run.openPanel(tab, "output");
  assert(JSON.stringify((await reopenedFlow.output()).rows) === JSON.stringify(rowsStopped) && await savedPrice(stoppedCopy.session, "carpet") === 23,
    "the quote saved from a stopped Excel does not hold the same rows and prices", (await reopenedFlow.output()).rows);
  assert(JSON.stringify(await run.record(sharedId)) === newest, "saving a stopped Excel's work as a new quote changed the other quote");
  await tab.locator("#backToDashboardButton").click();
  for (const id of [sharedId, stoppedCopy.session]) await tab.locator(`#dashboardSessionsList [data-quote-session-id="${id}"]`).waitFor({ state: "visible", timeout: 30000 });
  result.stoppedExcel = { quote: sharedId, copy: stoppedCopy.session, panel: stoppedCopy.panel };

  // 7. A quote with a row in Output that has no price yet, everything saved: a refresh says nothing and shows the newest
  // quote, right after Confirm, after this page's own change and after another browser's or another tab's.
  const door = { id: "door", section: "Synthetic Structures", text: "Storage room door with lock", quantity: 1, unit: "nos" };
  await run.setScenario({ raw: { ...scenario.raw,
    quote_basis_sections: [...scenario.raw.quote_basis_sections, { id: slug(door.section), title: door.section,
      lines: [{ id: door.id, tag: "Include", text: door.text, quantity: door.quantity, unit: door.unit, confidence_pct: 95, pricing_keyword: "" }] }],
    line_items: [...scenario.raw.line_items, { source_basis_line_id: door.id, section: door.section, description: door.text, quantity: door.quantity, unit: door.unit, pricing_keyword: "" }] } });
  const page = await run.signedInPage({ address: "198.51.100.7" });
  const elsewhere = await run.signedInPage({ address: "198.51.100.8" });
  await run.buildToBasis(page);
  await (await run.basisControl(page, door.id, '.basis-line-tag-button:is([data-basis-tag="Include"], [data-basis-tag="Custom"])')).click();
  await idle(page);
  await run.tickOpenLines(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(page);
  const unpricedId = await page.evaluate(() => state.quoteSessionId);
  const refreshes = [];
  const refreshShows = async (where, carpetPrice) => {
    const opened = await refresh(page);
    await page.waitForFunction((value) => quoteSaveConflict.held()
      || effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === "carpet")) === value, carpetPrice, { timeout: 15000 }).catch(() => {});
    const seen = { ...opened, held: await page.evaluate(() => quoteSaveConflict.held()), dialog: await dialog(page), carpet: await price(page, "carpet"), door: await price(page, door.id) };
    assert(seen.view === "quote" && seen.session === unpricedId && !seen.held && !seen.dialog && seen.carpet === carpetPrice && seen.door === null,
      `${where}: a refresh with nothing unsaved does not quietly show the newest quote`, seen);
    refreshes.push(where);
  };
  const priceElsewhere = async (other, value) => {
    await openOnOtherBrowser(other, unpricedId);
    await run.openPanel(other, "output");
    await editPrice(other, "carpet", value);
    await idle(other);
    assert(await savedPrice(unpricedId, "carpet") === value, "the other page's price was not saved");
  };
  await refreshShows("right after Confirm", await price(page, "carpet"));
  await run.openPanel(page, "basis");
  await run.confirm(page);
  await idle(page);
  await priceElsewhere(elsewhere, 31);
  await refreshShows("another browser saved after Confirm", 31);
  await editPrice(page, "carpet", 32);
  await idle(page);
  await refreshShows("after its own change", 32);
  const secondTab = await page.context().newPage();
  secondTab.on("pageerror", (error) => run.pageErrors.push(error.message));
  await secondTab.goto(run.server.baseUrl);
  await secondTab.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await priceElsewhere(secondTab, 33);
  await refreshShows("another tab saved", 33);
  result.unpricedRow = { quote: unpricedId, refreshes };
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
