// Step messages you can see (#250): one popup at the bottom right shows them. An error stays until its X is pressed;
// a warning fades by itself and never hides an error. Cases: an analysis that finds no booth (wrong upload), an Excel
// refused because the quote's company profile was deleted, Next while offline, a save refused for its exchange rate, and
// files that cannot be used (Upload, company profile, pricing import). Each says its error code (docs/error-codes.md).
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
  const page = await run.signedInPage();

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

  // 1c. Confirm with rows still to decide says why on every press, not only the first; an analysed quote whose Quote
  // Company details are incomplete does the same on Next. Neither is the AI's doing, so neither says so.
  // The button is greyed but answers a press.
  const pressTwice = async (label, expected) => {
    for (const press of ["first", "second"]) {
      await page.evaluate(() => { document.querySelector("#aiFailureBanner").hidden = true; });
      await page.locator("#sideNextButton").click({ force: true });
      const said = await page.evaluate(() => { const box = document.querySelector("#aiFailureBanner"); return box.hidden ? "" : box.innerText.replace(/\s+/g, " ").trim(); });
      check(expected.test(said), label + ": the " + press + " press says the wrong thing", said);
      (result.blockedPresses ||= []).push(label + ", " + press + ": " + said);
    }
    await page.evaluate(() => clearAiFailureBanner());
  };
  await pressTwice("Confirm", /^Rows need a decision\. Resolve all review lines before confirming quotation basis\. Code: NEEDS_INPUT\.$/);
  await page.evaluate(() => setSidePanel("quote_company", { force: true }));
  const signatory = await page.locator("#companySignatoryEditor").innerText();
  await page.locator("#companySignatoryEditor").fill("");
  await pressTwice("Quote Company", /^This step is blocked\. Complete Quote Company details before starting analysis: .+ Code: NEEDS_INPUT\.$/);
  await page.locator("#companySignatoryEditor").fill(signatory);
  await page.evaluate(() => setSidePanel("basis", { force: true }));
  await idle(page);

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

  // 4. Next on Customer while offline says why once, in the step's "Quote not saved" dialog (no second popup).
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

  if (broken.length) throw new Error(broken.length + " step message checks failed: " + broken.join(" | "));
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
