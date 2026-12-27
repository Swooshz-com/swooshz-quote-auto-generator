// What a refused press says, what the Dashboard says of a finished quote, and where a refresh opens it (#250).
// Each part is a run of its own. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { assert } from "./lib/synthetic-quote-run.mjs";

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
  await checks.flow.toDashboard();

  // files-8: a quote with an Excel and no PDF ever made.
  await checks.page.locator(`#dashboardSessionsList [data-quote-session-id="${other}"]`).click();
  const pdf = async () => checks.page.evaluate((quoteId) => ["pdf", "xlsx"].map((kind) => dashboardExportAvailabilityItem(dashboardSessionById(quoteId), kind, kind.toUpperCase()).statusText), other);
  checks.expect(await pdf(), ["PDF unavailable", "XLSX ready"], "the Dashboard says a PDF that was never made needs making again");

  // files-9: the Excel link of a page opened before the pricing reference changed.
  await checks.changeReference();
  await checks.page.locator(`${panel} [data-dashboard-panel-action="download-xlsx"], ${panel} a[href*="/download/xlsx"]`).first().click();
  await checks.saidSomething(/its pricing reference changed.*Code: NOT_FOUND/, "the link does not name the cause");
  await checks.flow.refresh();
  await listed();
  checks.expect((await pdf())[1], "XLSX needs regeneration", "an Excel whose pricing reference changed is not said to need making again");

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

await new FinishedQuoteChecks("refused-press").runPart({ list });
