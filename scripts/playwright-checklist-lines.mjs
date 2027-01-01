// Lines of the release checklist (docs/internal-uat.md) that no other browser check uses the page for (#390 row 70): what the
// Dashboard lists by sort, date, status and page, its Clear selection, the Terms and Privacy links, the two file buttons of
// Settings > Pricing Reference, pictures dropped on Upload, and the red messages for a file nobody can read and a quantity
// too long for the Excel. Each part is a run of its own on database storage, as live keeps quotes. Synthetic data, mocked AI
// reply, loopback only, no paid AI.
import fs from "node:fs/promises";
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { openImportTab } from "./lib/quote-flow-steps.mjs";
import { assert } from "./lib/synthetic-quote-run.mjs";

const SCREENS = { computer: { width: 1440, height: 900 }, phone: { width: 375, height: 812 } };
const DAY = 24 * 60 * 60 * 1000;
// 23 quotes, more than a page of any size. Quote n was created 3n days ago. The even ones were changed since, two of them
// just now, so Created and Modified put them in another order.
const QUOTES = Array.from({ length: 23 }, (_, index) => {
  const n = index + 1;
  const changed = n % 2 ? 3 * n - 0.5 : n <= 4 ? n / 1e6 : n / 2 + 0.3;
  return { n, id: `quote-listed-${String(n).padStart(2, "0")}`, created: 3 * n, changed };
});
const newestFirst = (field, quotes = QUOTES) => [...quotes].sort((a, b) => a[field] - b[field]).map(({ n }) => n);
// The day so many days ago, as a date box has it.
const day = (ago) => {
  const date = new Date(Date.now() - ago * DAY);
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
};

// The quotes the Dashboard shows, by their number and in its order.
const listed = (page) => page.locator("#dashboardSessionsList .dashboard-session-card").evaluateAll((cards) => (
  cards.map((card) => Number(card.dataset.quoteSessionId.match(/^quote-listed-(\d+)$/)?.[1]))));
const text = (page, selector) => page.locator(selector).innerText();
const choose = (page, selector, value) => page.locator(selector).selectOption(value);

// One quote saved as the page saves it, and the 23 as copies of it with their own dates.
async function fillDashboard({ page, run, flow }) {
  const maker = await run.signedInPage({ address: "203.0.113.71" });
  await run.buildToBasis(maker, { startAnalysis: false });
  await maker.waitForFunction(() => state.quoteSessionId && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  const source = await maker.evaluate(() => state.quoteSessionId);
  await maker.context().close();
  const rows = QUOTES.map(({ id, created, changed }) => ({ id, created: new Date(Date.now() - created * DAY).toISOString(),
    changed: new Date(Date.now() - changed * DAY).toISOString() }));
  const value = (name) => `json_extract(wanted.value, '$.${name}')`;
  const [, added] = await run.database(`insert into sqag_quote_sessions (workspace_id, session_id, metadata_json, draft_files_json, created_at, updated_at)
    select workspace_id, ${value("id")}, json_set(metadata_json, '$.session_id', ${value("id")}, '$.created_at', ${value("created")}, '$.updated_at', ${value("changed")}), '[]', ${value("created")}, ${value("changed")}
    from sqag_quote_sessions, json_each(?) wanted where session_id = ?`, [JSON.stringify(rows), source]);
  assert(added === QUOTES.length, "the synthetic quotes were not added", added);
  await run.database("delete from sqag_quote_sessions where session_id = ?", [source]);
  await flow.refresh();
  await page.waitForFunction((count) => state.quoteSessions.length === count, QUOTES.length, { timeout: 30000 });
}

async function sorts({ page, expect }) {
  await choose(page, "#dashboardPageSizeSelect", "0");
  for (const [value, field] of [["modified", "changed"], ["created", "created"]]) {
    await choose(page, "#dashboardSortSelect", value);
    expect(await listed(page), newestFirst(field), `DB-04: Sort by ${value} has another order`);
  }
}

async function dates({ page, expect }, screen) {
  const range = page.locator("#dashboardCustomDateRange");
  const summary = () => text(page, "#dashboardDateFilterSummary");
  await choose(page, "#dashboardPageSizeSelect", "0");
  expect([await range.isVisible(), await summary()], [false, "Date filter: all 23 sessions"], `DB-05: All dates on a ${screen} shows a range`);
  for (const [value, days] of [["today", 0.001], ["7d", 7], ["30d", 30], ["all", Infinity]]) {
    await choose(page, "#dashboardDateFilter", value);
    expect([await listed(page), await range.isVisible()], [newestFirst("created", QUOTES.filter(({ changed }) => changed < days)), false],
      `DB-05: ${value} on a ${screen} lists other quotes`);
  }
  await choose(page, "#dashboardDateFilter", "custom");
  expect([await range.isVisible(), await listed(page)], [true, newestFirst("created")], `DB-05: Custom range on a ${screen} starts without every quote`);
  const [from, to] = [day(20), day(5)];
  for (const [box, value] of [["#dashboardDateStartInput", from], ["#dashboardDateEndInput", to]]) {
    await page.locator(box).fill(value);
    await page.locator(box).dispatchEvent("change");
  }
  const within = QUOTES.filter(({ changed }) => day(changed) >= from && day(changed) <= to);
  assert(within.length > 2 && within.length < 20, "the made-up range proves nothing", within.length);
  expect([await listed(page), await summary()], [newestFirst("created", within), `Date filter: ${within.length} of 23 sessions`], `DB-05: From and To on a ${screen} list other quotes`);
  // As the page starts, for the next screen.
  await page.evaluate(() => {
    Object.assign(state, { dashboardDateFilter: "all", dashboardCustomDateStart: "", dashboardCustomDateEnd: "" });
    renderQuoteDashboard();
  });
}

async function pages({ page, expect }, screen) {
  const order = newestFirst("created");
  for (const size of [5, 10, 20, 0]) {
    await choose(page, "#dashboardPageSizeSelect", String(size));
    const step = size || order.length;
    const ranges = Array.from({ length: Math.ceil(order.length / step) }, (_, index) => order.slice(index * step, (index + 1) * step));
    const names = ranges.map((range, index) => `${index * step + 1}-${index * step + range.length}`);
    expect(await page.locator("#dashboardRangeSelect option").allInnerTexts(), names, `DB-07: Show ${size} on a ${screen} offers other ranges`);
    for (const [index, name] of names.entries()) {
      await choose(page, "#dashboardRangeSelect", { label: name });
      expect([await listed(page), await text(page, "#dashboardSessionCount")], [ranges[index], `Showing ${name} of 23 sessions.`], `DB-07: Show ${size}, range ${name} on a ${screen} is another list`);
    }
  }
}

async function selection({ page, expect }) {
  const shown = async () => [await page.locator("#dashboardStartTitle").isVisible() && await text(page, "#dashboardStartTitle"),
    await page.locator("#dashboardSelectedSessionPanel").isVisible(), await page.locator('#dashboardSessionsList [aria-selected="true"]').count()];
  for (const button of [".dashboard-clear-selection-action", ".dashboard-selected-close"]) {
    await page.locator("#dashboardSessionsList .dashboard-session-card").first().click();
    expect(await shown(), [false, true, 1], "DB-14: a pressed quote is not the one in the panel");
    await page.locator(`#dashboardSelectedSessionPanel ${button}`).click();
    expect(await shown(), ["No session selected", false, 0], `DB-14: ${button} leaves the quote selected`);
  }
}

async function links({ page, expect }, screen) {
  for (const [name, address, title] of [["Terms", "/terms", "Terms of Use"], ["Privacy Notice", "/privacy", "Privacy Notice"]]) {
    const opened = page.context().waitForEvent("page", { timeout: 15000 });
    await page.getByRole("link", { name, exact: true }).click();
    const tab = await opened;
    await tab.waitForLoadState();
    expect([new URL(tab.url()).pathname, await text(tab, "h1")], [address, `Swooshz Quote Generator ${title}`], `SI-06: ${name} on a ${screen} opens another page`);
    await tab.close();
    expect(await page.locator("#dashboardSessionsList").isVisible(), true, `SI-06: ${name} on a ${screen} took the app's own tab`);
  }
}

// What a button downloads: its name and its bytes.
async function download(page, selector) {
  const started = page.waitForEvent("download", { timeout: 30000 });
  await page.locator(selector).click();
  const file = await started;
  return [file.suggestedFilename(), await fs.readFile(await file.path())];
}

async function pricingFiles({ page, run, expect }) {
  const buttons = async () => [await page.locator("#exportPricingReferenceButton").isVisible(), await page.locator("#pricingReferenceTemplateButton").isVisible()];
  const brief = (items) => items.map((item) => [item.section, item.description, Number(item.internal_cost)].join(" | ")).sort();
  const importFile = async (name, buffer) => {
    await page.locator("#pricingReferenceFile").setInputFiles({ name, mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer });
    await page.waitForFunction(() => !pricingReferenceOperationBusy() && !state.editingPricingReferenceId && state.pendingPricingReference?.items?.length, null, { timeout: 30000 });
    return brief(await page.evaluate(() => state.pendingPricingReference.items));
  };
  const list = "synthetic-reference"; // as run.seedDatabase() saves it
  await page.locator("#settingsButton").click();
  await choose(page, "#deletePricingReferenceSelect", `company::${list}`);
  await page.waitForFunction((id) => state.editingPricingReferenceId === id && !pricingReferenceOperationBusy(), list, { timeout: 30000 });
  expect(await buttons(), [true, false], "PR-07: Manage has other buttons than Export Selected");
  const [exportName, exported] = await download(page, "#exportPricingReferenceButton");
  expect(exportName, "Synthetic-Reference-pricing-reference.xlsx", "PR-07: the exported list has another name");
  await openImportTab(page);
  expect(await buttons(), [false, true], "PR-07: Import has other buttons than Download Template");
  const [templateName, template] = await download(page, "#pricingReferenceTemplateButton");
  expect([templateName, template.subarray(0, 2).toString()], ["pricing-reference-template.xlsx", "PK"], "PR-07: Download Template gives another file");
  const { body } = await run.api(page, "GET", `/api/settings/pricing-references/${list}?source=company`);
  expect(await importFile(exportName, exported), brief(body.pricing_reference.items), "PR-07: the exported list does not import again");
}

async function dashboard(checks) {
  const { page } = checks;
  const at = { page, run: checks.run, expect: checks.expect.bind(checks) };
  await fillDashboard(checks);
  await sorts(at);
  for (const [screen, size] of Object.entries(SCREENS)) {
    await page.setViewportSize(size);
    await dates(at, screen);
    await pages(at, screen);
    await links(at, screen);
  }
  await page.setViewportSize(SCREENS.computer);
  await selection(at);
  await pricingFiles(at);
}

// A JPG of this many bytes: a small picture with comments in it.
async function largePhoto(page, bytes) {
  const small = Buffer.from(await page.evaluate(() => {
    const canvas = Object.assign(document.createElement("canvas"), { width: 64, height: 48 });
    canvas.getContext("2d").fillRect(8, 8, 30, 20);
    return canvas.toDataURL("image/jpeg").split(",")[1];
  }), "base64");
  const comment = Buffer.concat([Buffer.from([0xff, 0xfe, 0xff, 0xff]), Buffer.alloc(0xffff - 2, "made up ")]);
  return Buffer.concat([small.subarray(0, 2), ...Array(Math.ceil(bytes / comment.length)).fill(comment), small.subarray(2)]);
}

// Start Analysis on a new quote with these files. That saves it, and the window it opens starts the analysis.
async function analyse({ page }, files, { saved = true } = {}) {
  await newQuote(page);
  await page.locator("#imageInput").setInputFiles(files);
  await page.locator("#fileList .file-item").nth(files.length - 1).waitFor({ timeout: 60000 });
  await page.locator("#sideNextButton").click();
  if (saved) await page.locator("#analysisConfirmStartButton").click();
}

// Leaves the open quote, also one the app asks about because it was never saved.
async function toDashboard(page) {
  if (!await page.locator("#backToDashboardButton").isVisible()) return;
  await page.locator("#backToDashboardButton").click();
  const left = () => page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await Promise.race([left(), page.locator("#confirmResetDraftButton").click({ timeout: 30000 }).catch(() => {})]);
  await left();
}

async function newQuote(page) {
  await toDashboard(page);
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor();
}

async function droppedPictures({ page, expect }, picture) {
  await newQuote(page);
  await page.evaluate((contents) => {
    const transfer = new DataTransfer();
    for (const name of ["front.png", "side.png"]) {
      transfer.items.add(new File([Uint8Array.from(atob(contents), (letter) => letter.charCodeAt(0)), name], name, { type: "image/png" }));
    }
    elements.dropzone.dispatchEvent(new DragEvent("drop", { dataTransfer: transfer, bubbles: true, cancelable: true }));
  }, picture.toString("base64"));
  await page.locator("#fileList .file-item").nth(1).waitFor({ timeout: 15000 }).catch(() => {});
  expect([await page.locator("#fileList .file-item strong").allInnerTexts(), await page.locator("#imageUploadStatus").textContent()],
    [["front.png", "side.png"], "2 new reference files added."], "UP-03: two dropped pictures are not added");
}

const REFERENCE = String.raw` Reference: ERR-[0-9A-F]{8}\.`;
const UNREADABLE = {
  "test.png": String.raw`We could not read test\.png\. Save it in another format, such as JPG, and upload it again\.`,
  "plan.pdf": String.raw`We could not read plan\.pdf\. It is damaged or needs a password\. Save it again as a PDF without a password, or as pictures, and upload it again\.`,
};

// How often the stand-in AI was asked.
const aiRuns = async (run) => JSON.parse(await fs.readFile(path.join(run.runRoot, "mock-provider-count.json"), "utf8").catch(() => '{"mock_invocations":0}')).mock_invocations;
const WORDS = { name: "test.png", mimeType: "image/png", buffer: Buffer.from("These are words, not a picture.") };

async function unreadableFiles(checks, picture) {
  const booth = { name: "booth.png", mimeType: "image/png", buffer: picture };
  for (const file of [WORDS, { name: "plan.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n%%EOF") }]) {
    await analyse(checks, [booth, file]);
    await checks.saidSomething(new RegExp(`^AI analysis failed\\. ${UNREADABLE[file.name]}${REFERENCE} Code: FILE_UNREADABLE\\.$`), `ER-10: ${file.name} is not refused as it should be`);
    checks.expect(await aiRuns(checks.run), 0, `ER-10: the AI was asked about ${file.name}`);
  }
}

// A quote this large has its files looked at as it is saved, before any analysis, and is not saved.
async function unreadableFileInALargeQuote(checks) {
  const { page, run } = checks;
  const before = await aiRuns(run);
  const photo = await largePhoto(page, 14 * 1024 * 1024);
  const photos = [1, 2, 3].map((number) => ({ name: `photo-${number}.jpg`, mimeType: "image/jpeg", buffer: Buffer.concat([photo, Buffer.from([number])]) }));
  await analyse(checks, [...photos, WORDS], { saved: false });
  await page.locator("#excelGeneratingModal.is-ready").waitFor({ timeout: 60000 });
  const [title, said] = [await text(page, "#excelGeneratingTitle"), await text(page, "#excelGeneratingMessage")];
  checks.expect([title, new RegExp(`^Quote could not be saved\\. ${UNREADABLE["test.png"]} Code: FILE_UNREADABLE\\.$`).test(said) || said], ["Quote not saved", true],
    "ER-10: a large quote with test.png is not refused as it should be");
  checks.expect(await aiRuns(run), before, "ER-10: the AI was asked about a quote that was not saved");
}

async function longQuantity(checks) {
  const { page, flow } = checks;
  const words = "sqm synthetic carpet tile";
  await toDashboard(page);
  await checks.priced();
  const type = async (quantity) => {
    const row = await page.evaluate((description) => state.outputRows.findIndex((entry) => entry.description === description), words);
    await page.locator(`tr[data-output-row="${row}"] [data-output-edit-field="quantity"]`).click();
    const editor = page.locator("[data-output-editor-field]").first();
    await editor.fill(quantity);
    await editor.press("Enter");
    await flow.idle();
    return row + 1;
  };
  const row = await type("1234.567");
  await page.locator("#sideDownloadButton").click();
  await checks.saidSomething(new RegExp(String.raw`^Row ${row} \("${words}"\): the quantity 1234\.567 is too long for the Excel's quantity column\. `
    + String.raw`Shorten it, for example to 1234\.57, then try again\.${REFERENCE} Code: NEEDS_INPUT\.$`), "ER-12: a quantity too long for the Excel is not named as it should be");
  await type("1234.57");
  await flow.checkExcelIsOutput(await flow.excel());
}

// The quotes saved so far are drafts, the open one has its Excel and is then changed, and a release's own are finished.
async function statuses(checks) {
  const { page, run, flow } = checks;
  const ids = () => page.locator("#dashboardSessionsList .dashboard-session-card").evaluateAll((cards) => cards.map((card) => card.dataset.quoteSessionId).sort());
  const changed = await flow.quoteId();
  await checks.changeProjectNumber();
  await flow.toDashboard();
  const { body } = await run.api(page, "GET", "/api/quote-sessions");
  const drafts = body.quote_sessions.map((quote) => quote.session_id).filter((id) => id !== changed);
  const finished = Object.values(await checks.releaseQuotes());
  await choose(page, "#dashboardPageSizeSelect", "0");
  assert(drafts.length && finished.length, "the made-up quotes prove nothing", { drafts, finished });
  for (const [status, quotes] of [["draft", drafts], ["draft-modified", [changed]], ["generated", finished], ["all", [...drafts, changed, ...finished]]]) {
    await choose(page, "#dashboardStatusFilter", status);
    checks.expect(await ids(), [...quotes].sort(), `DB-06: Status ${status} lists other quotes`);
  }
}

async function refusals(checks) {
  const picture = await checks.run.png(checks.page, 60, 40);
  await droppedPictures({ page: checks.page, expect: checks.expect.bind(checks) }, picture);
  await unreadableFiles(checks, picture);
  await longQuantity(checks);
  await statuses(checks);
  await unreadableFileInALargeQuote(checks); // last: the page does not leave a quote it cannot save
}

await new FinishedQuoteChecks("checklist-lines").runPart({ dashboard, refusals });
