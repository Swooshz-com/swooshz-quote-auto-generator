// Step messages you can see (#250): one popup at the bottom right shows them. An error stays until its X is pressed;
// a warning fades by itself and never hides an error. Cases: an analysis that finds no booth (wrong upload), an Excel
// refused because the quote's company profile was deleted, Next while offline or blocked, a save refused for its exchange
// rate, Logout that did not go through, files that cannot be used (Upload, company profile, logo, pricing import), a
// saved Excel that cannot be downloaded (Output and Dashboard) or a View PDF tab of one, Customer's Next with a field
// missing, Confirm after a failed analysis, another quote opened after that failure, and a Dashboard quote that could not be opened or copied.
// Each says its error code (docs/error-codes.md) on screen, on every try.
// Synthetic data, mock provider, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const run = new SyntheticQuoteRun("step-messages");
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const carpet = { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm" };
const keyword = slug(carpet.section) + "-" + slug(carpet.text.replace(/^sqm /, ""));
const booth = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: slug(carpet.section), title: carpet.section, lines: [
    { id: carpet.id, tag: "Include", text: carpet.text, quantity: carpet.quantity, unit: carpet.unit, confidence_pct: 95, pricing_keyword: keyword }] }],
  line_items: [{ source_basis_line_id: carpet.id, section: carpet.section, description: carpet.text, quantity: carpet.quantity, unit: carpet.unit, pricing_keyword: keyword }],
} };
// What the AI answers for a file with no booth in it: nothing to quote.
const noBooth = { raw: { analysis_findings: [], blocking_clarification_questions: [], project: {}, quote_basis_sections: [], line_items: [] } };
// An answer the server refuses with a support reference (a basis line without its confidence).
const unusable = { raw: { ...booth.raw, quote_basis_sections: booth.raw.quote_basis_sections.map((section) => ({ ...section,
  lines: section.lines.map(({ confidence_pct, ...line }) => line) })) } };
const NO_BOOTH = "Please upload the booth render images first so I can analyze the design and prepare the quote. This analysis was still charged.";
const result = {};
// The server takes 30 quote saves a minute from one client on each save route. Every browser here sends 24 or fewer in
// the whole run, so no minute comes near the limit however fast the run goes, with room for a few more save steps.
const MOST_SAVES_PER_BROWSER = 24;
// Review-round checks are collected, so one run says every one that fails.
const broken = [];
const check = (ok, message, detail) => { if (!ok) broken.push(message + (detail === undefined ? "" : ": " + JSON.stringify(detail))); };

const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const popup = (page) => page.evaluate(() => {
  const box = document.querySelector("#stepMessagePopup");
  const rect = box.getBoundingClientRect();
  return { shown: !box.hidden && getComputedStyle(box).display !== "none", error: box.classList.contains("is-error"),
    text: box.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim(),
    inView: rect.top >= 0 && rect.left >= 0 && rect.bottom <= innerHeight && rect.right <= innerWidth,
    // What staff see: displayed, whole in the window, and nothing over it.
    onScreen: box.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && rect.width > 0 && rect.height > 0
      && rect.top >= 0 && rect.left >= 0 && rect.bottom <= innerHeight && rect.right <= innerWidth
      && box.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2)),
    banner: !document.querySelector("#aiFailureBanner").hidden };
});
const waitForPopup = (page) => page.waitForFunction(() => !document.querySelector("#stepMessagePopup").hidden, null, { timeout: 60000 });
// An error stays past the warning fade time, and its X closes it.
const expectErrorStaysUntilClosed = async (page, label) => {
  await page.waitForTimeout(7000);
  const later = await popup(page);
  assert(later.shown && later.error, label + ": the error faded by itself", later);
  await page.locator("#stepMessagePopupClose").click();
  assert(!(await popup(page)).shown, label + ": the X did not close the error");
};

try {
  await run.start(noBooth);
  let page = await run.signedInPage();

  // 1. A file with no booth: the analysis says to upload booth renders, and that it was still charged.
  const realBasisReady = run.basisReady.bind(run);
  run.basisReady = async () => {};
  await run.buildToBasis(page);
  run.basisReady = realBasisReady;
  await waitForPopup(page);
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  const noBoothSeen = await popup(page);
  assert(noBoothSeen.shown && noBoothSeen.error && noBoothSeen.inView && !noBoothSeen.banner
    && noBoothSeen.text.startsWith(NO_BOOTH) && /Reference: ERR-[0-9A-F]{8}\. Code: DESIGN_REQUIRED\.$/.test(noBoothSeen.text),
    "a file with no booth did not ask for booth renders in the popup", noBoothSeen);
  for (const width of [1440, 375]) {
    await page.setViewportSize({ width, height: width > 400 ? 900 : 812 });
    const file = path.join(run.runRoot, `step-message-error-${width}.png`);
    await page.screenshot({ path: file });
    const fits = await popup(page);
    assert(fits.inView, "the popup does not fit at " + width + " px", fits);
    const close = await page.locator("#stepMessagePopupClose").boundingBox();
    check(width > 640 || (close.width >= 44 && close.height >= 44), "the X is smaller than 44 px on a phone", close);
    (result.screenshots ||= {})[width] = file;
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  result.noBooth = noBoothSeen.text.replace(/ERR-[0-9A-F]{8}/, "ERR-…");

  // 1b. The right file, analysed again: the no-booth error goes when the new analysis starts and does not come back.
  await fs.writeFile(run.scenarioPath, JSON.stringify(booth));
  await page.locator("#analyseAgainButton").click();
  await page.locator("#analysisConfirmStartButton").click();
  await run.basisReady(page);
  const retried = await popup(page);
  check(!retried.shown, "the no-booth error stayed after a successful analysis", retried);
  result.retryClearsAnalysisError = true;

  // 1c. A blocked Next or Confirm says why on every press, where staff can see it, also after the X; its tooltip stays.
  // The message follows its reason and goes with it. The button is greyed but answers a press.
  const close = async () => { if ((await popup(page)).shown) await page.locator("#stepMessagePopupClose").click(); };
  let next = page.locator("#sideNextButton");
  const pressBlocked = async (label, expected) => {
    for (const press of ["first", "second", "third, after the X"]) {
      if (press.startsWith("third")) await close();
      await next.click({ force: true });
      const said = await popup(page);
      check(said.onScreen && said.error && expected.test(said.text), label + ": the " + press + " press is not said on screen", said);
      check(await next.getAttribute("title"), label + ": the " + press + " press took the button's tooltip away");
      (result.blockedPresses ||= []).push(label + ", " + press + ": " + (said.onScreen ? said.text : "nothing on screen"));
    }
  };
  const gone = async (label) => { const left = await popup(page); check(!left.shown, label + ": the message stayed after its reason was gone", left); };

  await pressBlocked("Confirm", /^Rows need a decision\. Resolve all review lines before confirming quotation basis\. Code: NEEDS_INPUT\.$/);
  // Closed by staff, it does not come back by itself.
  await close();
  await page.evaluate(() => syncControlStates());
  check(!(await popup(page)).shown, "a closed blocked message came back without a press");
  await page.evaluate(() => setSidePanel("quote_company", { force: true }));
  const signatory = await page.locator("#companySignatoryEditor").innerText();
  await page.locator("#companySignatoryEditor").fill("");
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 900 });
    await pressBlocked(`Quote Company at ${width} px`, /^This step is blocked\. Complete Quote Company details before starting analysis: .+ Code: NEEDS_INPUT\.$/);
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.locator("#companySignatoryEditor").fill(signatory);
  await idle(page);
  await gone("Quote Company");
  await page.evaluate(() => setSidePanel("basis", { force: true }));
  check(!(await popup(page)).shown && !(await popup(page)).banner, "Quote Basis says it is blocked with nothing missing", await popup(page));
  // Confirm, its rows decided one by one.
  await next.click({ force: true });
  check((await popup(page)).onScreen, "Confirm is not refused on screen");
  await run.tickOpenLines(page);
  await idle(page);
  await gone("Confirm");

  // 2. A warning fades by itself, and a warning never hides an error.
  if ((await popup(page)).shown) await page.locator("#stepMessagePopupClose").click();
  await page.evaluate(() => renderMessages(["Synthetic warning."], "warn"));
  assert((await popup(page)).shown && !(await popup(page)).error, "a warning did not show");
  await page.waitForFunction(() => document.querySelector("#stepMessagePopup").hidden, null, { timeout: 10000 });
  await page.evaluate(() => { renderMessages(["Synthetic error."], "error"); renderMessages(["Synthetic warning."], "warn"); renderMessages([]); });
  const kept = await popup(page);
  assert(kept.shown && kept.error && kept.text === "Synthetic error. Code: INTERNAL_ERROR.", "a warning or a clear hid an open error", kept);
  await page.locator("#stepMessagePopupClose").click();
  result.warningFades = true;
  // Escape closes an error as its X does.
  await page.evaluate(() => { document.activeElement?.blur?.(); renderMessages(["Synthetic Escape error."], "error"); });
  await page.keyboard.press("Escape");
  check(!(await popup(page)).shown, "Escape did not close the error");

  // 3. A real quote; its company profile is deleted; Download Excel says why, in view, while Output is scrolled down.
  await fs.writeFile(run.scenarioPath, JSON.stringify(booth));
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await run.buildToBasis(page);
  await run.tickOpenLines(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(page);

  // Output's own warnings keep their spacing: 8 px between boxes, 14 px before the table, hidden when there are none.
  const warningLayout = await page.evaluate(() => {
    renderOutputValidationMessages(["Synthetic warning one.", "Synthetic warning two."]);
    const list = elements.pricingReviewMessages;
    const [first, second] = [...list.children].map((node) => node.getBoundingClientRect());
    const next = list.nextElementSibling.getBoundingClientRect();
    const shown = { gap: Math.round(second.top - first.bottom), after: Math.round(next.top - list.getBoundingClientRect().bottom) };
    renderOutputValidationMessages([]);
    return { ...shown, emptyDisplay: getComputedStyle(list).display };
  });
  check(warningLayout.gap === 8 && warningLayout.after === 14 && warningLayout.emptyDisplay === "none", "Output warnings lost their spacing", warningLayout);
  result.outputWarningLayout = warningLayout;

  // The popup never covers Back, at any width, with the page scrolled to its end (Quote Basis stacks Back over Next
  // on narrow screens).
  await run.openPanel(page, "basis");
  for (const width of [1440, 1024, 768, 375]) {
    await page.setViewportSize({ width, height: width > 400 ? 900 : 812 });
    await page.evaluate((width) => { renderMessages([`Synthetic footer check at ${width} px.`], "error"); window.scrollTo(0, document.body.scrollHeight); }, width);
    await page.waitForTimeout(150);
    const overlap = await page.evaluate(() => {
      const box = document.querySelector("#stepMessagePopup").getBoundingClientRect();
      const back = document.querySelector("#sideBackButton").getBoundingClientRect();
      return { popupBottom: Math.round(box.bottom), backTop: Math.round(back.top),
        overlaps: box.left < back.right && box.right > back.left && box.top < back.bottom && box.bottom > back.top };
    });
    check(!overlap.overlaps, "the popup covers Back at " + width + " px", overlap);
    await page.locator("#stepMessagePopupClose").click();
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  await run.openPanel(page, "output");
  const profileDirs = await fs.readdir(run.dirs.profiles);
  const profiles = await Promise.all(profileDirs.map(async (name) => ({ name, files: await Promise.all((await fs.readdir(path.join(run.dirs.profiles, name), { withFileTypes: true }))
    .filter((entry) => entry.isFile()).map(async (entry) => [entry.name, await fs.readFile(path.join(run.dirs.profiles, name, entry.name))])) })));
  await Promise.all(profileDirs.map((dir) => fs.rm(path.join(run.dirs.profiles, dir), { recursive: true, force: true })));
  await page.locator("#sideDownloadButton").scrollIntoViewIfNeeded();
  await page.locator("#sideDownloadButton").click();
  await waitForPopup(page);
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  const refused = await popup(page);
  assert(refused.shown && refused.error && refused.inView && refused.text.includes("Select a valid company profile before generating a quote.") && refused.text.endsWith(" Code: PROFILE_UNAVAILABLE."),
    "the Excel refusal after a profile delete is not visible", refused);
  await expectErrorStaysUntilClosed(page, "Excel refusal");
  result.exportRefusal = refused.text;
  // Closed, the refusal still shows on the next press: an error with no cause the app clears is never silenced.
  for (const press of [2, 3]) {
    await page.locator("#sideDownloadButton").click();
    await page.waitForFunction(() => !document.querySelector("#stepMessagePopup").hidden, null, { timeout: 20000 }).catch(() => {});
    await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
    const again = await popup(page);
    check(again.shown && again.error && again.text.includes("Select a valid company profile before generating a quote."),
      "the Excel refusal stayed silent on press " + press + " after its X", again);
    if (again.shown) await page.locator("#stepMessagePopupClose").click();
  }

  // Refused, not closed, then it works: the old refusal goes with the new try.
  await page.locator("#sideDownloadButton").click();
  await waitForPopup(page);
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  await Promise.all(profiles.map(({ name, files }) => fs.mkdir(path.join(run.dirs.profiles, name), { recursive: true })
    .then(() => Promise.all(files.map(([file, body]) => fs.writeFile(path.join(run.dirs.profiles, name, file), body))))));
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => state.downloadFile && !appIsBusy(), null, { timeout: 60000 }).catch(() => {});
  await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 30000 });
  const afterGood = { ...(await popup(page)), made: await page.evaluate(() => Boolean(state.downloadFile)) };
  check(afterGood.made && !afterGood.shown, "a refused Excel's message stayed over the Excel that was made", afterGood);
  // Download pressed while it is off says why on screen, also from the end of a long Output, and goes once the row is priced.
  await page.evaluate(() => { window.__row = { ...state.outputRows[0] }; Object.assign(state.outputRows[0], { quantity: null }); syncControlStates(); });
  for (const press of [1, 2]) {
    await page.locator("#sideDownloadButton").click({ force: true });
    const off = await popup(page);
    check(off.onScreen && off.text === "This step is blocked. Price every row first. Code: NEEDS_INPUT.", "Download pressed while off is not said on screen, press " + press, off);
    if (press === 1) await close();
  }
  await page.evaluate(() => { Object.assign(state.outputRows[0], window.__row); syncControlStates(); renderOutputValidationMessages([]); });
  await gone("Download Excel");

  // 3c. A saved Excel the server will not give says why in the popup, with its code, on every press, and no file is
  // saved; once it is given again, it downloads and the message is gone (#250). The real server answers: the quote's
  // own link asked with a publication that is not its current one, as an old link is; then no answer at all.
  const savedQuoteId = await page.evaluate(() => state.quoteSessionId);
  // Each Download Excel press saves the quote first: the presses run in another browser of the same staff member, its
  // own client for the per-minute save limit. They save the quote,
  // so this page leaves it first and opens it again after, as staff on two computers would.
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  const filePage = await run.signedInPage({ address: "192.0.2.27" });
  await run.openDashboardQuote(filePage, savedQuoteId);
  await run.openPanel(filePage, "output");
  const downloads = [];
  filePage.on("download", (download) => downloads.push(download.suggestedFilename()));
  const oldLink = (route) => route.continue({ url: route.request().url().replace(/publication=[0-9a-f]+/, "publication=" + "0".repeat(64)) });
  const noAnswer = (route) => route.abort("internetdisconnected");
  for (const [how, answer, expected] of [
    ["replaced", oldLink, /^This file is no longer available: a newer file replaced it, or the quote was deleted\. Open the quote again to get its current file\. Code: NOT_FOUND\.$/],
    ["lost", noAnswer, /^The file could not be downloaded\. Please try again\. Contact support if this keeps happening\. Reference: ERR-[0-9A-F]{8}\. Code: CONNECTION_LOST\.$/],
  ]) {
    await filePage.route("**/api/quote-sessions/*/download/xlsx*", answer);
    for (const press of [1, 2]) {
      await filePage.locator("#sideDownloadButton").click();
      await filePage.waitForFunction(() => !appIsBusy() && !document.querySelector("#stepMessagePopup").hidden, null, { timeout: 60000 }).catch(() => {});
      const refusedFile = await popup(filePage);
      check(refusedFile.onScreen && refusedFile.error && expected.test(refusedFile.text), `a ${how} saved Excel is not said on press ${press}`, refusedFile);
      (result.savedFileRefusals ||= []).push(refusedFile.text.replace(/ERR-[0-9A-F]{8}/, "ERR-..."));
      if ((await popup(filePage)).shown) await filePage.locator("#stepMessagePopupClose").click();
    }
    await filePage.unroute("**/api/quote-sessions/*/download/xlsx*", answer);
  }
  check(!downloads.length, "a refused saved Excel was saved as a file", downloads);
  const given = filePage.waitForEvent("download", { timeout: 60000 }).then((download) => download.suggestedFilename(), () => "");
  await filePage.locator("#sideDownloadButton").click();
  const savedName = await given;
  await filePage.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  check(savedName === "quotation.xlsx" && !(await popup(filePage)).shown, "the saved Excel did not download once it was given", { savedName, popup: await popup(filePage) });
  result.savedFileGivenAgain = savedName;
  await filePage.context().close();
  await run.openDashboardQuote(page, savedQuoteId);
  // The same older link from the Dashboard says why over the Dashboard. The Dashboard checks run in a second browser of
  // the same staff member, its own client for the per-minute save limit, so this page saves no more than before.
  const dash = await run.signedInPage({ address: "192.0.2.25" });
  await dash.waitForFunction((id) => state.activeAppView === "dashboard" && !appIsBusy()
    && document.querySelector(`#dashboardSessionsList [data-quote-session-id="${id}"]`), savedQuoteId, { timeout: 30000 });
  const dashDownloads = [];
  dash.on("download", (download) => dashDownloads.push(download.suggestedFilename()));
  const dashClose = async () => { if ((await popup(dash)).shown) await dash.locator("#stepMessagePopupClose").click(); };
  // Cards toggle in and out of the selection: click until the saved quote is the only one selected.
  const selectOnly = async (id) => {
    for (let clicks = 0; clicks < 10; clicks += 1) {
      const selected = await dash.evaluate(() => dashboardSelectedSessionIds());
      if (selected.length === 1 && selected[0] === id) return;
      const other = selected.find((value) => value !== id);
      await dash.locator(`#dashboardSessionsList [data-quote-session-id="${other || id}"]`).first().click();
    }
    throw new Error("the saved quote could not be selected alone on the Dashboard");
  };
  await selectOnly(savedQuoteId);
  await dash.route("**/api/quote-sessions/*/download/xlsx*", oldLink);
  await dash.locator("#dashboardSelectedSessionPanel .dashboard-export-action-row").getByText("XLSX").first().click();
  await waitForPopup(dash).catch(() => {});
  const dashboardFile = await popup(dash);
  await dash.unroute("**/api/quote-sessions/*/download/xlsx*", oldLink);
  check(dashboardFile.onScreen && /^This file is no longer available: .+ Code: NOT_FOUND\.$/.test(dashboardFile.text) && !dashDownloads.length,
    "a refused saved Excel is not said on the Dashboard", dashboardFile);
  // Its X closes the message only: the quote staff selected stays selected (#250).
  const dashboardSelection = () => dash.evaluate(() => ({ selected: dashboardSelectedSessionIds(), active: state.dashboardActiveSessionId }));
  const selectedBefore = await dashboardSelection();
  await dashClose();
  const selectedAfter = await dashboardSelection();
  check(JSON.stringify(selectedAfter) === JSON.stringify(selectedBefore) && selectedAfter.active === savedQuoteId,
    "closing an error with its X changed the Dashboard's selection", { selectedBefore, selectedAfter });
  result.selectionKeptAfterX = selectedAfter;

  // 4. Next on Customer with fields missing is greyed, but a press says why on screen, every press, also after the X
  // (#250); it used to be switched off, so a press said nothing. A new quote in another browser of the same staff member,
  // its own client for the per-minute save limit, so this page saves no more than before.
  const customerPage = await run.signedInPage({ address: "192.0.2.26" });
  await customerPage.locator("#newQuoteButton").click();
  await customerPage.locator("#imageIntake").waitFor({ state: "visible" });
  await customerPage.locator("#imageInput").setInputFiles([{ name: "customer-render.png", mimeType: "image/png", buffer: await run.png(customerPage, 800, 600) }]);
  await customerPage.locator("#fileList .file-item").first().waitFor({ state: "visible" });
  await customerPage.locator("#sideNextButton").click();
  await customerPage.locator("#customerDetailsPanel").waitFor({ state: "visible" });
  await idle(customerPage);
  const customerNext = customerPage.locator("#sideNextButton");
  for (const press of ["first", "second", "third, after the X"]) {
    if (press.startsWith("third") && (await popup(customerPage)).shown) await customerPage.locator("#stepMessagePopupClose").click();
    await customerNext.click({ force: true });
    const said = await popup(customerPage);
    check(said.onScreen && said.error && /^This step is blocked\. Complete Customer details: .+\. Code: NEEDS_INPUT\.$/.test(said.text),
      "Customer with fields missing: the " + press + " press is not said on screen", said);
    (result.blockedPresses ||= []).push("Customer with fields missing, " + press + ": " + (said.onScreen ? said.text : "nothing on screen"));
  }
  check(await customerNext.getAttribute("aria-disabled") === "true" && await customerPage.locator("#customerDetailsPanel").isVisible(),
    "Customer's Next is not greyed with fields missing, or it moved on");
  await customerPage.context().close();
  // Next on Customer while offline says why once, in the step's "Quote not saved" dialog (no second popup).
  await run.openPanel(page, "customer");
  await page.locator("#clientNameEditor").fill("Synthetic Customer Renamed");
  await idle(page);
  await page.context().setOffline(true);
  await page.locator("#sideNextButton").click();
  await page.locator("#excelGeneratingModal.is-open.is-ready").waitFor({ state: "visible", timeout: 30000 });
  const offline = { dialog: (await page.locator("#excelGeneratingModal").innerText()).replace(/\s+/g, " ").trim(), popup: await popup(page) };
  await page.context().setOffline(false);
  assert(offline.dialog.includes("Quote could not be saved because the connection was interrupted.") && offline.dialog.includes(" Code: CONNECTION_LOST.") && !offline.popup.shown,
    "Next while offline did not say why once", offline);
  // With that dialog open, Escape does not close a step error behind it.
  await page.evaluate(() => renderMessages(["Synthetic error behind a dialog."], "error"));
  await page.keyboard.press("Escape");
  check((await popup(page)).shown, "Escape closed a step error behind the Quote not saved dialog");
  if ((await popup(page)).shown) await page.locator("#stepMessagePopupClose").click({ force: true });
  if (await page.locator("#excelGeneratingModal.is-open").count()) await page.locator("#excelGeneratingCloseButton").click();
  await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 10000 });
  result.offlineNext = offline.dialog;

  // From here the quote is worked on in another browser of the same staff member, its own client for the per-minute save
  // limit, so neither browser sends more than MOST_SAVES_PER_BROWSER saves.
  await page.context().close();
  page = await run.signedInPage({ address: "192.0.2.28" });
  next = page.locator("#sideNextButton");
  await run.openDashboardQuote(page, savedQuoteId);
  await run.openPanel(page, "customer");

  // 4-2. The same when the connection takes its time to fail and an autosave waits behind Next's save (a field changed
  // just before the press): the waiting save starts as Next's fails, and must not take its message away. Said on every press.
  await idle(page);
  const slowLoss = (route) => setTimeout(() => route.abort("internetdisconnected").catch(() => {}), 2500);
  for (const [step, editor, value] of [["customer", "#quoteDate", "2026-12-0"], ["quote_company", "#companySignatoryEditor", "Synthetic Signatory "]]) {
    if (await page.evaluate(() => state.activeSidePanel) !== step) await run.openPanel(page, step);
    await page.route("**/api/**", slowLoss);
    for (const press of [1, 2]) {
      await page.locator(editor).fill(value + press);
      const waiting = await page.evaluate(() => { queueQuoteSessionDraftStateSave(); return quoteSessionDraftSaveTimer?.kind; });
      assert(waiting === "timer", "no autosave waits behind Next on " + step, waiting);
      await page.locator("#sideNextButton").click();
      await page.waitForFunction(() => appIsBusy(), null, { timeout: 5000 });
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
      const dialog = page.locator("#excelGeneratingModal.is-open.is-ready");
      const said = await dialog.count() ? (await dialog.innerText()).replace(/\s+/g, " ").trim() : "";
      check(said.includes("Quote not saved Quote could not be saved because the connection was interrupted.") && said.includes(" Code: CONNECTION_LOST."),
        `Next on ${step} with a slow lost connection says nothing on press ${press}`, said);
      const kept = await page.evaluate(() => [state.activeSidePanel, elements.quoteDate.value, elements.companySignatory.value]);
      check(kept[0] === step && kept.includes(value + press), `Next on ${step} with a slow lost connection lost the change`, kept);
      if (await dialog.count()) await page.locator("#excelGeneratingCloseButton").click();
    }
    await page.unroute("**/api/**", slowLoss);
    // Back online, the change is saved.
    await page.evaluate(() => queueQuoteSessionDraftStateSave());
    await idle(page);
    await page.locator("#sideNextButton").click();
    await page.waitForFunction((from) => state.activeSidePanel !== from && !appIsBusy(), step, { timeout: 30000 });
  }
  await run.openPanel(page, "customer");

  // 4a. The same holds for a dialog the Escape key does not close itself.
  await page.evaluate(() => { elements.feedbackModal.hidden = false; document.activeElement?.blur?.(); renderMessages(["Synthetic error behind another dialog."], "error"); });
  await page.keyboard.press("Escape");
  check((await popup(page)).shown, "Escape closed a step error behind an open dialog");
  await page.evaluate(() => { elements.feedbackModal.hidden = true; });
  if ((await popup(page)).shown) await page.locator("#stepMessagePopupClose").click();

  // 4b. Start Analysis whose request cannot reach the server says so in the popup, in view (it used to fill a banner on
  // Quote Basis only).
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  const cutOff = (route) => (route.request().method() === "POST" ? route.abort("internetdisconnected") : route.continue());
  await page.route("**/api/jobs", cutOff);
  run.basisReady = async () => {};
  await run.buildToBasis(page);
  run.basisReady = realBasisReady;
  await waitForPopup(page);
  await page.unroute("**/api/jobs", cutOff);
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  const startFailed = await popup(page);
  assert(startFailed.shown && startFailed.error && startFailed.inView && !startFailed.banner && startFailed.text.startsWith("AI analysis failed.")
    && startFailed.text.endsWith(" Code: CONNECTION_LOST."),
    "Start Analysis without a connection did not say so in view", startFailed);
  await page.locator("#stepMessagePopupClose").click();
  result.offlineAnalysis = startFailed.text;

  // 5. A save refused for its exchange rate names the rate, not a general failure.
  await page.evaluate(() => {
    const failure = quoteSessionSaveFailureFrom({ status: 400, data: { status: "blocked", reason_code: "exchange_rate_invalid",
      errors: ["Enter an exchange rate above 0 on the Customer step."] } });
    renderMessages([quoteSessionDraftSynchronizationFailureMessage(failure)], "error");
  });
  const rate = await popup(page);
  assert(rate.text === "Quote could not be saved. Enter an exchange rate above 0 on the Customer step. Code: NEEDS_INPUT.", "a rate refusal reads as a general failure", rate);
  await page.locator("#stepMessagePopupClose").click();
  result.rateRefusal = rate.text;

  // 6. Step messages belong to the steps: leaving for the Dashboard closes an open error, so it never covers the Dashboard.
  await page.evaluate(() => renderMessages(["Synthetic step error."], "error"));
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  assert(!(await popup(page)).shown, "a step error stayed open over the Dashboard");
  result.closesOnDashboard = true;

  // 7. An ordinary analysis failure (refused with a support reference) shows in the popup, not the page banner.
  await fs.writeFile(run.scenarioPath, JSON.stringify(unusable));
  run.basisReady = async () => {};
  await run.buildToBasis(page);
  run.basisReady = realBasisReady;
  await page.waitForFunction(() => !appIsBusy() && (!document.querySelector("#stepMessagePopup").hidden || !document.querySelector("#aiFailureBanner").hidden),
    null, { timeout: 60000 });
  const failed = await popup(page);
  check(failed.shown && failed.error && !failed.banner && failed.text.startsWith("AI analysis failed. Please try again.")
    && /Reference: ERR-[0-9A-F]{8}\. Code: ANALYSIS_FAILED\.$/.test(failed.text), "an ordinary analysis failure did not show in the popup", failed);
  if (failed.shown) await page.locator("#stepMessagePopupClose").click();
  result.analysisFailure = failed.text.replace(/ERR-[0-9A-F]{8}/, "ERR-…");
  // 8. A pricing review error shows once; closed, it stays closed (and silent) on every step until its cause changes.
  await page.evaluate(() => {
    window.__stepMessageWrites = 0;
    new MutationObserver(() => { window.__stepMessageWrites += 1; }).observe(elements.stepMessagePopupMessages, { childList: true, characterData: true, subtree: true });
    setQuoteCommercialReview("pricing_reference_digest_mismatch");
    syncControlStates();
    syncControlStates();
  });
  const review = await popup(page);
  check(review.shown && review.error && review.text.startsWith("Pricing review required") && review.text.endsWith(" Code: PRICING_REFERENCE_UNAVAILABLE."), "the pricing review error did not show", review);
  if (review.shown) await page.locator("#stepMessagePopupClose").click();
  await run.openPanel(page, "customer");
  await page.locator("#clientAttentionEditor").fill("Synthetic Reviewer Two");
  await page.evaluate(() => syncControlStates());
  const afterClose = { ...(await popup(page)), writes: await page.evaluate(() => window.__stepMessageWrites) };
  check(!afterClose.shown && afterClose.writes <= 2, "a closed review error came back or was announced again", afterClose);
  await page.evaluate(() => { clearQuoteCommercialReview(); syncControlStates(); setQuoteCommercialReview("pricing_reference_digest_mismatch"); syncControlStates(); });
  check((await popup(page)).shown, "a new pricing review did not show after the earlier one cleared");
  await page.evaluate(() => { clearQuoteCommercialReview(); syncControlStates(); });
  check(!(await popup(page)).shown, "the review error stayed after the review cleared");
  result.reviewShownOnce = afterClose.writes;

  // 9. An error closed on one quote shows again on the next one.
  await page.evaluate(() => showAiFailureBanner());
  if (!(await popup(page)).shown) check(false, "a synthetic analysis error did not show");
  else await page.locator("#stepMessagePopupClose").click();
  await page.evaluate(() => showAiFailureBanner());
  check(!(await popup(page)).shown, "a closed analysis error came back on the same quote");
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });

  // 9b. A View PDF tab that opens a refused file reads it in plain words, not the server's JSON (#250).
  const tab = await page.context().newPage();
  const tabAnswer = await tab.goto(`${run.server.baseUrl}/api/quote-sessions/${savedQuoteId}/view/pdf?publication=${"0".repeat(64)}`);
  const tabText = (await tab.locator("body").innerText()).trim();
  check(tabAnswer.status() === 404 && tabText === "This file is no longer available: a newer file replaced it, or the quote was deleted. Open the quote again to get its current file. Code: NOT_FOUND.",
    "a refused View PDF tab does not read in plain words", { status: tabAnswer.status(), tabText });
  result.refusedPdfTab = tabText;
  await tab.close();

  // 9c. A quote that could not be opened says so on the Dashboard; opening it again clears that old message, and so does
  // copying it (#250, PR 587 G2 L5). The quote's answer is sent without its draft, as a quote saved without one is.
  const noDraft = async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    delete body.quote_session.draft_state;
    await route.fulfill({ response, json: body });
  };
  const restoreMessage = () => dash.locator("#dashboardSelectedSessionPanel .dashboard-restore-message").innerText({ timeout: 2000 }).catch(() => "");
  // Copied first: once Modify opened the quote, Duplicate copies the page's own draft of it instead.
  let copiedQuoteId = "";
  check(await dash.evaluate((id) => state.quoteSessionId !== id, savedQuoteId), "the Dashboard browser still holds the saved quote, so Duplicate would copy its own draft");
  for (const [label, action, said] of [["copied", "duplicate-session", /^This quote session does not have saved draft data to duplicate\. Code: STATE_CONFLICT\.$/],
    ["opened", "modify-session", /^This quote session does not have saved draft data to modify\. Code: STATE_CONFLICT\.$/]]) {
    await selectOnly(savedQuoteId);
    await dash.route(`**/api/quote-sessions/${savedQuoteId}`, noDraft);
    await dash.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="${action}"]`).click();
    await dash.waitForFunction(() => !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
    const notOpened = await restoreMessage();
    check(said.test(notOpened), `a quote that could not be ${label} does not say so`, notOpened);
    await dash.unroute(`**/api/quote-sessions/${savedQuoteId}`, noDraft);
    await dash.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="${action}"]`).click();
    if (action === "modify-session") {
      // Opened, then back on the Dashboard with the same quote selected.
      await dash.waitForFunction(() => state.activeAppView === "quote" && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
      await dash.locator("#backToDashboardButton").click();
    }
    // A copy stays on the Dashboard, selected.
    await dash.waitForFunction(() => state.activeAppView === "dashboard" && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
    const after = { message: await restoreMessage(), selected: await dash.evaluate(() => state.dashboardActiveSessionId) };
    check(!after.message, `the old "could not open" message stayed after the quote was ${label} again`, after);
    if (action === "duplicate-session") copiedQuoteId = after.selected;
    (result.oldOpenMessageCleared ||= []).push(label);
  }

  // 9d. After an analysis the AI failed, Confirm says the failure again on every press, also after the X, with the
  // failure's own reference, and Next's tooltip says the same (#250, PR 587 G2 L5, PR 607 G2 L1 to L3). It used to stop
  // first at the placeholder line the failure left ("Rows need a decision"). The analysis runs for real; its finished job
  // answers as the server's local starter draft does when the AI fails, which the mock AI never gives.
  // The copy made in 9c fails first, with its own reference: 9e opens it after the saved quote's failure.
  assert(copiedQuoteId && copiedQuoteId !== savedQuoteId, "9c left no copy of the saved quote", { copiedQuoteId, savedQuoteId });
  await run.setScenario(booth);
  const openQuote = async (id) => {
    await selectOnly(id);
    await dash.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="modify-session"]`).click();
    await dash.waitForFunction((id) => state.activeAppView === "quote" && state.quoteSessionId === id && !state.quoteSessionRestoreBusy && !appIsBusy(), id, { timeout: 30000 });
    await idle(dash);
  };
  const toDashboard = async () => {
    await dash.locator("#backToDashboardButton").click();
    await dash.waitForFunction(() => state.activeAppView === "dashboard" && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
  };
  const jobPoll = /\/api\/jobs\/[^/?]+(\?.*)?$/;
  const openAndFailAnalysis = async (id, reference) => {
    const aiFailedJob = async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      if (body.result && typeof body.result === "object") Object.assign(body.result, { source: "local", ai_failed: true, error_reference: reference });
      await route.fulfill({ response, json: body });
    };
    await openQuote(id);
    await dash.route(jobPoll, aiFailedJob);
    await run.openPanel(dash, "basis");
    await dash.locator("#analyseAgainButton").click();
    await dash.locator("#analysisConfirmStartButton").click();
    await dash.waitForFunction(() => state.aiFailed && !appIsBusy(), null, { timeout: 60000 }).catch(() => {});
    await dash.unroute(jobPoll, aiFailedJob);
    await idle(dash);
  };
  await openAndFailAnalysis(copiedQuoteId, "ERR-0000C0B1");
  await toDashboard();
  await openAndFailAnalysis(savedQuoteId, "ERR-0000ABCD");
  const failedAnalysis = /^AI analysis failed\. .+ Reference: ERR-0000ABCD\. Code: ANALYSIS_FAILED\.$/;
  const failedAnswer = await popup(dash);
  check(failedAnswer.onScreen && failedAnalysis.test(failedAnswer.text), "an analysis the AI failed was not said", failedAnswer);
  result.failedAnalysis = failedAnswer.text;
  if (failedAnswer.shown) await dashClose();
  for (const press of [1, 2]) {
    await dash.locator("#sideNextButton").click({ force: true });
    await waitForPopup(dash).catch(() => {});
    await dash.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    const again = await popup(dash);
    check(again.onScreen && again.text === failedAnswer.text && failedAnalysis.test(again.text),
      "Confirm after a failed analysis did not say it, with its reference, on press " + press, again);
    const tooltip = await dash.locator("#sideNextButton").getAttribute("title");
    check(tooltip === again.text, "Next's tooltip after a failed analysis does not say what its press says on press " + press, { tooltip, said: again.text });
    (result.confirmAfterFailedAnalysis ||= []).push({ said: again.text, tooltip });
    await dashClose();
  }

  // 9e. Another quote opened in the same tab never shows that failure's reference, which would send support to the wrong
  // record (#250, PR 616 G2 L1). The copy's own analysis failed too, so it still says so as it opens, in Next's tooltip
  // and on Confirm: a quote that had not failed would say nothing and hide a leftover reference.
  await toDashboard();
  await openQuote(copiedQuoteId);
  const opened = await popup(dash);
  const openedTooltip = await dash.locator("#sideNextButton").getAttribute("title");
  await dashClose();
  await dash.locator("#sideNextButton").click({ force: true });
  await waitForPopup(dash).catch(() => {});
  await dash.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
  const pressed = await popup(dash);
  const reopened = { opened: opened.text, tooltip: openedTooltip, pressed: pressed.text };
  for (const [where, text] of Object.entries(reopened)) {
    check(!/ERR-/.test(text), "a quote opened after another quote's failed analysis shows an old reference (" + where + ")", text);
    check(/^AI analysis failed\. .+ Code: ANALYSIS_FAILED\.$/.test(text), "a reopened quote whose own analysis failed does not say so (" + where + ")", text);
  }
  check(opened.onScreen && pressed.onScreen, "a reopened quote's failed analysis is not said on screen", { opened, pressed });
  result.reopenedAfterAnotherFailure = reopened;
  await dash.context().close();

  // Logout that does not go through says so on every try, also after the X, offline or refused.
  const refuseLogout = { offline: [(route) => route.abort("internetdisconnected"), "CONNECTION_LOST"],
    refused: [(route) => route.fulfill({ status: 403, contentType: "application/json", body: JSON.stringify({ status: "blocked", errors: ["Synthetic refusal."], error_code: "CSRF_INVALID" }) }), "CSRF_INVALID"] };
  for (const [how, [answer, code]] of Object.entries(refuseLogout)) {
    await page.route("**/logout", answer);
    for (const attempt of [1, 2, 3]) {
      await page.locator("#topbarLogoutLink").click();
      await waitForPopup(page).catch(() => {});
      const logout = await popup(page);
      check(logout.onScreen && logout.text === `You are still signed in. Please try Logout again. Code: ${code}.`, `Logout ${how}, try ${attempt}, is not said on screen`, logout);
      await close();
    }
    await page.unroute("**/logout", answer);
  }

  // A pricing import that fails says so over Settings, opened from the Dashboard.
  await page.locator("#settingsButton").click();
  await page.locator("#pricingReferenceModal").waitFor({ state: "visible" });
  await page.locator("#pricingReferenceImportTab").click();
  for (const [name, body, pattern] of [
    ["prices.txt", "synthetic", /^Upload a \.xlsx, \.csv, or \.md pricing reference file\. Code: UNSUPPORTED_MEDIA\.$/],
    ["prices.csv", "", /^This file has no rows to import\. Code: NEEDS_INPUT\.$/],
    ["prices.xlsx", "Example Customer Pte Ltd FAKE-KEY-0123456789", /^This file could not be read\. .* Reference: ERR-[0-9A-F]{8}\. Code: FILE_UNREADABLE\.$/],
  ]) {
    await page.locator("#pricingReferenceFile").setInputFiles({ name, mimeType: "application/octet-stream", buffer: Buffer.from(body) });
    await page.waitForFunction(() => !document.querySelector("#stepMessagePopup").hidden && !state.pricingReferenceImportBusy, null, { timeout: 30000 }).catch(() => {});
    const importFailed = { ...(await popup(page)), panel: await page.locator("#pricingReferencePreview").innerText() };
    check(importFailed.error && importFailed.inView && pattern.test(importFailed.text) && !/Example Customer|FAKE-KEY/.test(importFailed.text + importFailed.panel),
      "a failed pricing import was not said: " + name, importFailed);
    if (importFailed.shown) await page.locator("#stepMessagePopupClose").click();
    (result.failedImports ||= []).push(importFailed.text.replace(/ERR-[0-9A-F]{8}/, "ERR-..."));
  }
  await page.locator("#pricingReferenceCancelButton").click();
  await page.locator("#pricingReferenceModal").waitFor({ state: "hidden" });

  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible" });
  await page.evaluate(() => showAiFailureBanner());
  check((await popup(page)).shown, "an error closed on one quote stayed silent on a new one");
  if ((await popup(page)).shown) await page.locator("#stepMessagePopupClose").click();

  // 9b. Next on Upload with no files says why on every press, and the message goes once a file is added (10).
  await pressBlocked("Upload", /^This step is blocked\. Add reference files before opening this step\. Code: DESIGN_REQUIRED\.$/);

  // 10. A wrong file in Upload says so in the popup, every time, and goes once a right one is added.
  const secretName = "Example Customer Pte Ltd FAKE-KEY-0123456789.txt";
  const wrongFile = { name: secretName, mimeType: "text/plain", buffer: Buffer.from("synthetic") };
  for (const attempt of [1, 2]) {
    await page.locator("#imageInput").setInputFiles(wrongFile);
    await waitForPopup(page).catch(() => {});
    const upload = await popup(page);
    check(upload.error && upload.inView && upload.text === "Add JPG, PNG, WebP or PDF files only. Code: UNSUPPORTED_MEDIA.", "a wrong upload was not said on try " + attempt, upload);
    if (attempt === 1 && upload.shown) await page.locator("#stepMessagePopupClose").click();
    result.wrongUpload = upload.text;
  }
  await page.locator("#imageInput").setInputFiles({ name: "right.png", mimeType: "image/png", buffer: await run.png(page, 80, 60) });
  await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
  check(!(await popup(page)).shown, "the wrong upload message stayed after a right file");
  await page.locator("#fileList .file-item button").first().click();
  await next.click({ force: true });
  check((await popup(page)).onScreen, "Upload's Next is not refused on screen after its file was removed");
  await page.locator("#imageInput").setInputFiles({ name: "right.png", mimeType: "image/png", buffer: await run.png(page, 80, 60) });
  await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
  await idle(page);
  await gone("Upload");
  // 10b. Files left out of an upload that also had a good file, or only a repeated one, are named in the popup, every
  // time, while the good file is added (#250, PR 587 G2 L5).
  const goodFile = { name: "second.png", mimeType: "image/png", buffer: await run.png(page, 90, 70) };
  for (const [label, files, count] of [["with a good file", [goodFile, wrongFile], 2], ["with a repeated file", [goodFile, wrongFile], 2]]) {
    await page.locator("#imageInput").setInputFiles(files);
    await waitForPopup(page).catch(() => {});
    await page.waitForFunction((count) => state.images.length === count && !appIsBusy(), count, { timeout: 20000 }).catch(() => {});
    const leftOut = { ...(await popup(page)), files: await page.evaluate(() => state.images.length),
      status: await page.locator("#imageUploadStatus").innerText().catch(() => "") };
    check(leftOut.onScreen && leftOut.text === "Add JPG, PNG, WebP or PDF files only. Code: UNSUPPORTED_MEDIA." && leftOut.files === count,
      "a file left out of an upload " + label + " is not said", leftOut);
    (result.leftOutOfUpload ||= []).push(`${label}: ${leftOut.text} (${leftOut.status})`);
    await close();
  }

  // 11. A company profile file that is not one says so in plain words, never the browser's own, which quote the file.
  await page.evaluate(() => setSidePanel("quote_company", { force: true }));
  for (const text of ['{ "Example Customer Pte Ltd": FAKE-KEY-0123456789', '{ "note": "Example Customer Pte Ltd" }']) {
    await page.locator("#importPresetFile").setInputFiles({ name: "profile.json", mimeType: "application/json", buffer: Buffer.from(text) });
    await waitForPopup(page).catch(() => {});
    const profileFile = await popup(page);
    check(profileFile.error && profileFile.text === "This is not a company profile file. Choose a .json file saved with Export Profile. Code: FILE_UNREADABLE.",
      "a bad profile file was not refused in plain words", profileFile);
    result.badProfileFile = profileFile.text;
    if (profileFile.shown) await page.locator("#stepMessagePopupClose").click();
  }

  // 12. A wrong logo, and a profile that cannot be exported, say so on every try, also after the X.
  for (const attempt of [1, 2]) {
    await page.locator("#headerLogoInput").setInputFiles({ name: "logo.gif", mimeType: "image/gif", buffer: Buffer.from("GIF89a") });
    await waitForPopup(page).catch(() => {});
    const logo = await popup(page);
    check(logo.onScreen && / Code: UNSUPPORTED_MEDIA\.$/.test(logo.text), "a wrong logo is not said on screen on try " + attempt, logo);
    result.wrongLogo = logo.text;
    if (attempt === 1) await close();
  }
  await page.locator("#headerLogoInput").setInputFiles({ name: "logo.png", mimeType: "image/png", buffer: await run.png(page, 80, 60) });
  await page.waitForFunction(() => state.headerLogo?.name === "logo.png", null, { timeout: 20000 });
  await gone("The wrong logo");
  await page.route("**/api/settings/profiles/*/export.json", (route) => route.abort("internetdisconnected"));
  await page.evaluate(() => {
    state.companyProfiles.push({ id: "synthetic-profile", label: "Synthetic profile", defaults: {} });
    renderPresetOptions();
    selectPresetValue(companyProfileOptionValue("synthetic-profile"));
  });
  for (const attempt of [1, 2]) {
    await page.evaluate(() => elements.exportPresetButton.click());
    await waitForPopup(page).catch(() => {});
    const exported = await popup(page);
    check(exported.onScreen && exported.text.endsWith(" Code: CONNECTION_LOST."), "a failed profile export is not said on screen on try " + attempt, exported);
    await close();
  }

  // 13. The app that cannot read its session says so over the Dashboard, the first thing staff see.
  await page.route("**/api/session", (route) => route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Synthetic."], error_code: "INTERNAL_ERROR" }) }));
  await page.reload();
  await waitForPopup(page).catch(() => {});
  const unopened = await popup(page);
  check(unopened.onScreen && unopened.text.endsWith(" Code: INTERNAL_ERROR."), "an app that cannot open says nothing", unopened);
  result.unopened = unopened.text;

  // 14. No browser here comes near the server's 30 quote saves a minute, so one more save step cannot trip it (#250).
  result.saveTotals = run.saves.totals();
  check(run.saves.most() <= MOST_SAVES_PER_BROWSER, "a browser here sends more than " + MOST_SAVES_PER_BROWSER + " quote saves", result.saveTotals);

  if (broken.length) throw new Error(broken.length + " step message checks failed: " + broken.join(" | "));
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
