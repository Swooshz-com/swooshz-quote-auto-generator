// What a refused press says, what the Dashboard says of a finished quote, and where a refresh opens it (#250).
// Each part is a run of its own. Synthetic data, mocked AI reply, loopback only, no paid AI.
import fs from "node:fs/promises";
import { DETAILS, FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { QuoteFlow, same } from "./lib/quote-flow-steps.mjs";
import { asIssued, assert } from "./lib/synthetic-quote-run.mjs";

// What the Dashboard and Output say of a finished quote: sorted, its files, and one quote that cannot be opened or copied.
async function list(checks) {
  const cards = () => checks.page.locator("#dashboardSessionsList [data-quote-session-id]:visible").count();
  const panel = "#dashboardSelectedSessionPanel";
  const listed = () => checks.page.locator("#dashboardSessionsList [data-quote-session-id]").first().waitFor({ state: "visible", timeout: 30000 });
  const other = await checks.finished();
  await checks.flow.toDashboard();
  const id = await checks.finished();
  const kept = await checks.keeps(id, { files: true });
  await checks.flow.toDashboard();

  // files-3: each sort only reorders the rows on the screen; a row changed while sorted is that row.
  await checks.run.openDashboardQuote(checks.page, id);
  await checks.run.openPanel(checks.page, "output");
  const rows = () => checks.page.locator('#pricingMatchesBody [data-output-edit-field="description"]').allInnerTexts().then((texts) => texts.map((text) => text.trim()));
  const inOrder = await rows();
  for (const mode of ["category", "category_name", "name"]) {
    await checks.page.locator("#outputSortMode").selectOption(mode);
    await checks.flow.toDashboard();
    await kept(`Sort by ${mode}`);
    await checks.run.openDashboardQuote(checks.page, id);
    await checks.run.openPanel(checks.page, "output");
    checks.expect(await rows(), inOrder, "the rows are not in pricing reference order again");
  }
  await checks.page.locator("#outputSortMode").selectOption("name");
  const byName = await rows();
  checks.expect(byName, [...inOrder].sort((a, b) => a.localeCompare(b)), "Sort by Name does not sort the rows on the screen");
  await checks.page.locator('#pricingMatchesBody tr').nth(0).locator('[data-output-edit-field="quantity"]').click();
  await checks.page.locator("[data-output-editor-field]").fill("7");
  await checks.page.locator("[data-output-editor-field]").press("Enter");
  checks.expect(await checks.page.evaluate(() => state.outputRows.filter((row) => Number(row.quantity) === 7).map((row) => row.description)), [byName[0]], "a quantity typed in a sorted table went to another row");
  // A row the Excel cannot hold is refused by the number it has on the screen.
  const long = "sqm synthetic vinyl floor finish";
  assert(byName.indexOf(long) !== inOrder.indexOf(long), "the row stands at the same place in both orders", inOrder);
  await checks.page.locator("#pricingMatchesBody tr").nth(byName.indexOf(long)).locator('[data-output-edit-field="quantity"]').click();
  await checks.page.locator("[data-output-editor-field]").fill("12345678.12");
  await checks.page.locator("[data-output-editor-field]").press("Enter");
  await checks.page.locator("#sideDownloadButton").click();
  await checks.saidSomething(new RegExp(`Row ${byName.indexOf(long) + 1} \\("${long}"\\)`), "the refused row has another number on the screen");
  // The refusals listed on Output go along with their rows when the sort changes.
  await checks.page.locator("#pricingMatchesBody tr").nth(byName.indexOf(long)).locator('[data-output-edit-field="unit"]').click();
  await checks.page.locator("[data-output-editor-field]").fill("");
  await checks.page.locator("[data-output-editor-field]").press("Enter");
  for (const mode of ["name", "pricing_reference", "category"]) {
    await checks.page.locator("#outputSortMode").selectOption(mode);
    const place = (await rows()).indexOf(long) + 1;
    checks.expect((await checks.page.locator("#pricingReviewMessages").innerText()).match(/Row \d+: Unit is required\./g), [`Row ${place}: Unit is required.`], `the listed refusal names another row after Sort by ${mode}`);
  }
  await checks.flow.toDashboard();

  // files-8: a quote with an Excel and no PDF ever made.
  await checks.page.locator(`#dashboardSessionsList [data-quote-session-id="${other}"]`).click();
  const pdf = async () => checks.page.evaluate((quoteId) => ["pdf", "xlsx"].map((kind) => dashboardExportAvailabilityItem(dashboardSessionById(quoteId), kind, kind.toUpperCase()).statusText), other);
  checks.expect(await pdf(), ["PDF unavailable", asIssued("XLSX")], "the Dashboard says a PDF that was never made needs making again");

  // files-9: the pricing reference changed (#167 row 12). The Excel stays as issued: the link of a page opened before the
  // change still gives it, and so does the link after a refresh.
  const issued = async () => {
    const coming = checks.page.waitForEvent("download");
    await checks.page.locator(`${panel} a[href*="/download/xlsx"]`).first().click();
    return fs.readFile(await (await coming).path());
  };
  const before = await issued();
  await checks.changeReference();
  assert(before.length && before.equals(await issued()), "the link of an open Dashboard does not give the Excel as issued after the pricing reference changed");
  await checks.flow.refresh();
  await listed();
  checks.expect((await pdf())[1], asIssued("XLSX"), "an Excel whose pricing reference changed is not said to be as issued");
  await checks.page.locator(`#dashboardSessionsList [data-quote-session-id="${other}"]`).click();
  assert(before.equals(await issued()), "a refreshed Dashboard does not give the Excel as issued after the pricing reference changed");

  // files-2 and trouble-4: one quote fails to open or copy; the other cards stay, and the quote's panel says why.
  const total = await cards();
  assert(total === 2, "the Dashboard does not list both quotes", total);
  const failsAlone = async (action, words, how) => {
    if (await checks.page.evaluate(() => state.dashboardActiveSessionId) !== other) await checks.page.locator(`#dashboardSessionsList [data-quote-session-id="${other}"]`).click();
    await checks.page.locator(`${panel} [data-dashboard-panel-action="${action}"]`).click();
    await checks.page.waitForFunction(() => !state.quoteSessionRestoreBusy && !state.quoteSessionDashboardBusy && !appIsBusy(), null, { timeout: 60000 });
    checks.expect([await cards(), words.test(await checks.page.locator(panel).innerText())], [total, true], `${how} hides the list or does not say why`);
  };
  const failing = (route) => (route.request().method() === "GET" ? route.fulfill({ status: 500, contentType: "application/json", body: '{"status":"failed","errors":["Synthetic"]}' }) : route.fallback());
  await checks.page.route(`**/api/quote-sessions/${other}`, failing);
  for (const action of ["modify-session", "duplicate-session"]) await failsAlone(action, /Code: INTERNAL_ERROR/, `${action} that the server could not answer`);
  await checks.page.unroute(`**/api/quote-sessions/${other}`, failing);
  await checks.dropped("**/api/quote-sessions", () => failsAlone("duplicate-session", /Code: CONNECTION_LOST/, "a copy whose save got no answer"));
  await checks.flow.openBrowser(); // that copy stays on the page it was made on, for its next save
  await listed();
  assert((await checks.run.api(checks.page, "DELETE", `/api/quote-sessions/${other}`)).status === 200, "the quote was not deleted");
  for (const action of ["modify-session", "duplicate-session"]) await failsAlone(action, /no longer there.*Code: NOT_FOUND/s, `${action} on a quote deleted elsewhere`);
}

// What the page says of a press it refuses, and what it does not say of a quote with nothing in it.
async function messages(checks) {
  const { page } = checks;
  // A blocked Next is marked disabled for screen readers, but a press on it says why.
  const next = () => page.locator("#sideNextButton").click({ force: true });
  // start-5: a refresh of a new quote with nothing in it.
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible" });
  await checks.flow.refresh();
  checks.expect(await checks.said(), "", "an empty new quote asks for a pricing review after a refresh");
  await page.locator("#imageInput").setInputFiles([{ name: "render.png", mimeType: "image/png", buffer: await checks.run.png(page, 800, 600) }]);
  await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
  await next();
  await page.locator("#customerDetailsPanel").waitFor({ state: "visible" });
  checks.expect(await page.evaluate(() => [quoteCommercialReviewRequired(), state.pricingReferenceId]), [false, "synthetic-reference"], "a refreshed new quote has lost its pricing reference");
  await checks.flow.toDashboard();

  // start-4: an admin deleted the company profile. A first analysis and a Re-Analyse are refused before their start window.
  const synthetic = checks.run.companyPreset;
  const noProfile = /^AI analysis blocked\. Choose a company profile/;
  const refusedAtOnce = async (how) => {
    checks.expect([noProfile.test(await checks.said()), await page.locator("#analysisConfirmStartButton").isVisible()], [true, false], `${how} without a company profile opens its start window`);
    if (await checks.said()) await page.locator("#stepMessagePopupClose").click();
    else if (await page.locator("#analysisConfirmCancelButton").isVisible()) await page.locator("#analysisConfirmCancelButton").click();
  };
  await checks.makeProfile();
  const id = await checks.finished();
  await checks.flow.toDashboard();
  await checks.run.buildToBasis(page, { details: DETAILS, startAnalysis: false });
  await page.locator("#analysisConfirmCancelButton").click();
  await checks.flow.idle();
  await checks.deleteProfile();
  await checks.flow.refresh();
  await checks.run.openPanel(page, "quote_company");
  await next();
  await refusedAtOnce("A first analysis");
  await checks.flow.toDashboard();
  const kept = await checks.keeps(id, { files: true });
  await checks.open(id, "basis");
  await page.locator("#analyseAgainButton").click();
  await refusedAtOnce("Re-Analyse");
  // The quote itself opens and is read as before.
  await checks.run.openPanel(page, "quote_company");
  await next();
  await page.waitForFunction(() => !appIsBusy());
  checks.expect([await checks.said(), await page.evaluate(() => state.activeSidePanel)], ["", "basis"], "Next in Quote Company does not go on to the results");
  await checks.flow.toDashboard();
  await kept("a refused Re-Analyse and reading the quote");

  checks.run.companyPreset = synthetic;
  await checks.run.buildToBasis(page, { details: DETAILS, startAnalysis: false });
  await page.locator("#analysisConfirmCancelButton").click();

  // trouble-2: a first analysis that fails leaves nothing to decide; Confirm says that failure on every press.
  const unusable = (route) => (route.request().method() === "POST" ? route.fulfill({ status: 500, contentType: "application/json", body: '{"status":"failed","error_reference":"ERR-1234ABCD","errors":["Synthetic"]}' })
    : route.fulfill({ status: 404, contentType: "application/json", body: '{"error":"Not found"}' }));
  await page.route("**/api/jobs**", unusable);
  await page.route("**/api/jobs/**", unusable);
  await next();
  await page.locator("#analysisConfirmStartButton").click();
  const failure = await checks.saidSomething(/^AI analysis failed\..*ERR-1234ABCD/, "a failed start does not say so");
  await page.unroute("**/api/jobs**", unusable);
  await page.unroute("**/api/jobs/**", unusable);
  for (const press of ["first", "second"]) {
    await next();
    checks.expect(await checks.said(), failure, `the ${press} Confirm after a failed first analysis says something else`);
    if (await checks.said()) await page.locator("#stepMessagePopupClose").click();
  }
  await checks.flow.refresh();
  await next();
  checks.expect(/no quotation basis to confirm yet\. Press Re-Analyse/.test(await checks.said()), true, "after a refresh Confirm asks for decisions on no rows");
  if (await checks.said()) await page.locator("#stepMessagePopupClose").click();
  await page.locator("#analyseAgainButton").click();
  await page.locator("#analysisConfirmStartButton").click();
  await checks.run.basisReady(page);
  await checks.run.tickOpenLines(page);
  await checks.flow.confirmPricing();

  // settings-16 and trouble-5: a price that cannot be taken.
  const price = "[data-output-editor-field]";
  const shown = async () => page.evaluate(() => {
    const box = document.querySelector("[data-output-editor-field]");
    const rect = box?.getBoundingClientRect();
    return [Boolean(box) && document.activeElement === box, Boolean(rect) && rect.top >= 0 && rect.bottom <= innerHeight];
  });
  await checks.flow.openPriceEditor("sqm synthetic vinyl floor finish");
  await page.locator(price).fill("1234.565");
  await page.locator(price).press("Enter");
  checks.expect([/^This step is blocked\. Enter a nonnegative price/.test(await checks.said()), await shown()], [true, [true, true]], "Enter on a refused price says nothing");
  for (const [button, how] of [["#sideDownloadButton", "Download Excel"], ["#sideViewPdfButton", "View PDF"], ["#sideBackButton", "Back"], ["#backToDashboardButton", "Dashboard"]]) {
    if (await checks.said()) await page.locator("#stepMessagePopupClose").click();
    await page.locator(button).click({ force: true });
    checks.expect([/Enter a nonnegative price/.test(await checks.said()), await shown()], [true, [true, true]], `${how} with a refused price open says nothing`);
  }
  await page.locator(price).press("Escape");
  await page.waitForTimeout(300);
  checks.expect([await checks.said(), await page.locator(price).count()], ["", 0], "Escape does not take the refused price back");
}

// The step a refresh opens: the one staff were on, but never one the quote does not go as far as any more.
async function refresh(checks) {
  await checks.finished();
  // files-7: a refresh right after typing opens the same step with the text.
  for (const [panel, field, value] of [["quote_company", "#companyTitleEditor", "Synthetic late title"], ["images", "#knownDetails", "Synthetic detail typed late"]]) {
    await checks.run.openPanel(checks.page, panel);
    await checks.flow.idle();
    await checks.page.locator(field).fill(value);
    await checks.flow.refresh();
    checks.expect(await checks.page.evaluate((selector) => [state.activeSidePanel, String(document.querySelector(selector).value ?? document.querySelector(selector).innerText).trim()], field), [panel, value], "a refresh right after typing opens another step");
  }
  await checks.flow.openBrowser();

  // Another window changes the quote while this one stands on Output.
  const id = await checks.finished();
  await checks.flow.toDashboard();
  const meanwhile = async (change) => {
    await checks.open(id, "output");
    const other = new QuoteFlow(checks.run, await checks.run.signedInPage({ address: "203.0.113.71" }));
    await checks.run.openDashboardQuote(other.page, id);
    await change(other);
    await other.toDashboard();
    await other.page.context().close();
    await checks.flow.refresh();
    await checks.notBusy();
  };
  const stands = () => checks.page.evaluate(() => [state.activeSidePanel, sidePanelBlockReason(state.activeSidePanel), elements.sideDownloadButton.offsetParent !== null]);
  await meanwhile(async (other) => {
    await checks.run.openPanel(other.page, "basis");
    await other.typeQuantity("carpet", "50");
  });
  checks.expect(await stands(), ["basis", "", false], "a refresh opens an Output that Quote Basis has overtaken");
  await checks.run.tickOpenLines(checks.page);
  await checks.flow.confirmPricing();
  await checks.flow.toDashboard();
  await meanwhile(async (other) => {
    await checks.run.openPanel(other.page, "images");
    await other.page.locator("#fileList [data-remove-image]").first().click();
  });
  checks.expect(await stands(), ["images", "", false], "a refresh opens an Output without reference files");
}

// A workspace without any pricing reference: a new quote there has no prices that could need a review.
async function noReference(checks) {
  const route = "/api/settings/pricing-references/synthetic-reference?source=company";
  const { body } = await checks.run.api(checks.page, "GET", route);
  assert((await checks.run.api(checks.page, "DELETE", `${route}&save_revision=${encodeURIComponent(body.save_revision)}`, {})).status === 200, "the pricing reference was not deleted");
  await checks.flow.openBrowser();
  const { page } = checks;
  same(await page.evaluate(() => state.pricingReferences.length), 0, "the workspace still has a pricing reference");
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageInput").setInputFiles([{ name: "render.png", mimeType: "image/png", buffer: await checks.run.png(page, 800, 600) }]);
  await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
  await page.locator("#sideNextButton").click({ force: true });
  await page.waitForTimeout(1500);
  const said = await checks.said();
  checks.expect(said, "No pricing references found. Please contact an admin or import a pricing reference in Settings before generating a quote. Code: PRICING_REFERENCE_UNAVAILABLE.",
    "Next in Upload does not say that no pricing reference exists");
}

await new FinishedQuoteChecks("refused-press").runPart({ list, messages, refresh, noReference });
