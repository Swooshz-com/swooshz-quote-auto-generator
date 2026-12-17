// The size staff set or confirm on a line is the size every output holds (tests/fixtures/confirmed-quantity-cases.json):
// Output, the saved quote, the quote reopened elsewhere, a copy, both workbooks and, but for Output edits, a second
// Confirm, whatever size the catalogue name, the line's words or an AI reply starts with. Every step is done as staff do
// it, in the real page.
// All cases are checked at every stage before the run fails. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { spawnSync } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";

const run = new SyntheticQuoteRun("confirmed-quantities");
const { catalogue, cases } = JSON.parse(await fs.readFile(new URL("../tests/fixtures/confirmed-quantity-cases.json", import.meta.url), "utf8"));
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const titles = [...new Set(cases.map(({ line }) => line.section))];
const scenario = { basis_chat_reply: true, raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: titles.map((title) => ({ id: slug(title), title, lines: cases.filter(({ line }) => line.section === title)
    .map(({ id, line: { section, ...line } }) => ({ id, tag: "Include", confidence_pct: 95, pricing_keyword: "", ...line })) })),
  line_items: cases.filter(({ line }) => !line.note).map(({ id, line }) => ({ source_basis_line_id: id, section: line.section,
    description: line.text, quantity: line.quantity, unit: line.unit, pricing_keyword: line.pricing_keyword || "" })),
} };
const catalogueItems = catalogue.map((item) => ({ internal_cost: item.sale_unit_price, gst_multiplier: 1, markup_multiplier: 1, remarks: [], aliases: [],
  extra_values: [], match_terms: [], object_families: [], category_order: 90, item_order: 1, default_quantity: 1, default_quote_amount: item.sale_unit_price, ...item }));

const wrong = [];
const result = { stages: [], cases: cases.length };
const screenState = (page) => page.evaluate(() => JSON.stringify({ panel: state.activeSidePanel, errors: state.outputErrors, issues: state.pricingIssues,
  message: elements.excelGeneratingMessage?.textContent || "" }));
const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const ready = (page) => page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
const toDashboard = async (page) => {
  await idle(page);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
};
const toOutput = async (page) => {
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 }).catch(async (error) => {
    throw new Error("Confirm did not reach Output: " + await screenState(page), { cause: error });
  });
  await idle(page);
};
// The saved quote opened in a fresh browser, as on another computer. The app restarts on the same data, which also
// clears its per-minute save limit: these edits come faster than staff make them.
const reopen = async (sessionId, panel) => {
  for (const context of run.browser.contexts()) await context.close();
  await run.restartServer();
  const page = await run.signedInPage();
  await run.openDashboardQuote(page, sessionId);
  await run.openPanel(page, panel);
  // A reopened quote's files load after it shows; Confirm and Excel need the logo.
  await page.waitForFunction(() => Boolean(state.headerLogo?.data_url), null, { timeout: 20000 });
  return page;
};
const typeQuantity = async (page, id, value) => {
  await (await run.basisControl(page, id, "[data-basis-quantity-edit]")).click();
  const box = page.locator("#basisReviewSurface .basis-quantity-input").first();
  await box.fill(value);
  await box.press("Enter");
  await ready(page);
};
const revise = async (page, id, { message, reply }) => {
  await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ tag: null, quantity: null, unit: null, ...reply }));
  const at = await (await run.basisControl(page, id, "[data-basis-quantity-edit]"))
    .evaluate((button) => [button.dataset.basisSection, button.dataset.basisLineIndex]);
  await page.locator(`#basisReviewSurface [data-revise-section="${at[0]}"][data-revise-line-index="${at[1]}"]`).first().click();
  await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#basisChatPrompt").fill(message);
  await page.locator("#basisChatSendButton").click();
  await page.locator("#basisChatApplyButton:not([disabled])").waitFor({ state: "visible", timeout: 30000 });
  await page.locator("#basisChatApplyButton").click();
  await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
  await idle(page);
};
const basisStep = async (page, id, step) => {
  if (step.at === "re") await revise(page, id, step);
  else if (step.tag) await run.tag(page, id, step.tag);
  else await typeQuantity(page, id, step.quantity);
};
const editOutput = async (page, id, { field, value }) => {
  const index = await page.evaluate((wanted) => state.outputRows.findIndex((row) => row.source_basis_line_id === wanted), id);
  if (index < 0) return; // A row that is not there is reported by the next check.
  const cell = field === "price" ? '[data-output-edit-field="unit_price_override"][data-output-denomination="quote"]' : `[data-output-edit-field="${field}"]`;
  await page.locator(`tr[data-output-row="${index}"] ${cell}`).click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill(value);
  await editor.press(field === "description" ? "Tab" : "Enter"); // Enter in the description box starts a new line.
  await ready(page);
};
// Output holds the workbook back until every row has a price.
const priceOpenRows = async (page) => {
  for (const { id, price, mode } of await screenRows(page)) if (price === null && mode !== "Included") await editOutput(page, id, { field: "price", value: "1" });
  await idle(page);
};
const steps = (...at) => cases.flatMap(({ id, staff }) => staff.filter((step) => at.includes(step.at)).map((step) => [id, step]));
// What staff read in the Output table, with each row's unit price.
const screenRows = (page) => page.evaluate(() => [...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")].map((tr) => {
  const row = state.outputRows[Number(tr.dataset.outputRow)];
  const shown = (field) => tr.querySelector(`[data-output-edit-field="${field}"]`).innerText.trim();
  return { id: row.source_basis_line_id, quantity: Number(shown("quantity")), unit: shown("unit"), description: shown("description"),
    price: effectiveOutputUnitPrice(row), mode: row.price_mode };
}));
const savedRows = async (sessionId, key) => (await run.record(sessionId)).draft_state[key].map((row) => ({ id: row.source_basis_line_id,
  quantity: Number(row.quantity), unit: row.unit, description: row.description, price: row.pricing_authority?.price ?? null, mode: row.price_mode }));
const workbookRows = (file) => {
  const read = spawnSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"), ["-c",
    "import sys,zipfile,re,html,json; z=zipfile.ZipFile(sys.argv[1]); print(json.dumps([[html.unescape(v) for v in re.findall(r'<(?:v|t)[^>]*>([^<]*)<', row)] for n in z.namelist() if 'worksheets/sheet' in n for row in re.findall(r'<row .*?</row>', z.read(n).decode('utf8'), re.S)]))", file],
  { encoding: "utf8", maxBuffer: 1 << 26 });
  assert(read.status === 0, "the workbook cannot be read", read.stderr);
  return JSON.parse(read.stdout);
};
const download = async (page, name) => {
  const file = path.join(run.runRoot, name);
  const [event] = await Promise.all([page.waitForEvent("download", { timeout: 60000 }), page.locator("#sideDownloadButton").click()])
    .catch(async (error) => { throw new Error("no workbook: " + await screenState(page), { cause: error }); });
  await event.saveAs(file);
  await idle(page);
  return workbookRows(file);
};

// Each case's own row at this stage: every field the case names, with the answer this output gives where it differs
// on purpose. A case that bills nothing has no row.
const check = (stage, rows, { only = () => true, fields = null } = {}) => {
  result.stages.push(stage);
  for (const entry of cases) {
    if (!only(entry)) continue;
    const bills = entry.bills && { ...entry.bills, ...entry.outputs?.[stage] };
    const found = rows.filter((row) => row.id === entry.id);
    const ok = bills ? found.length === 1 && Object.entries(bills).every(([key, value]) => (fields && !fields.includes(key)) || found[0][key] === value)
      : !found.length;
    if (!ok) wrong.push({ stage, id: entry.id, wanted: bills, found });
  }
};
// The workbook has no line ids: each billed line is one row with its own words, quantity and unit.
const checkWorkbook = (stage, rows) => {
  result.stages.push(stage);
  const key = ({ description, quantity, unit }) => `${quantity} ${unit} | ${description}`;
  const wanted = cases.filter(({ bills }) => bills).map(({ bills }) => key(bills)).sort();
  const words = new Set(cases.filter(({ bills }) => bills).map(({ bills }) => bills.description));
  const found = rows.map((cells) => cells.map((cell) => cell.trim())).filter((cells) => cells.some((cell) => words.has(cell)))
    .map((cells) => { const at = cells.findIndex((cell) => words.has(cell)); return cells[at - 1] + " | " + cells[at]; }).sort();
  if (JSON.stringify(found) !== JSON.stringify(wanted)) {
    wrong.push({ stage, missing: wanted.filter((row) => !found.includes(row)), extra: found.filter((row) => !wanted.includes(row)) });
  }
  for (const { id, staff } of cases.filter(({ bills }) => !bills)) {
    const text = staff.at(-1).reply.text;
    if (rows.some((cells) => cells.some((cell) => cell.includes(text)))) wrong.push({ stage, id, billed: text });
  }
};

try {
  await run.start(scenario, { catalogueItems });
  let page = await run.signedInPage();
  await run.buildToBasis(page);
  const sessionId = await page.evaluate(() => state.quoteSessionId);
  for (const [id, step] of steps("basis", "re")) await basisStep(page, id, step);
  await run.tickOpenLines(page);
  // A line of the AI's own wording waits for its own tick.
  for (const id of await page.evaluate(() => state.quoteBasisSections.flatMap((section) => section.lines || [])
    .filter((line) => isPendingAiProposalLine(line)).map((line) => line.id))) await run.tag(page, id, "Custom");
  await idle(page);
  const editedInOutput = ({ staff }) => staff.some((step) => step.at === "output" && step.field !== "price");
  const sizes = ["quantity", "unit"];
  // The quote's own rows already hold the size shown on each line; words and prices are settled at Confirm.
  check("Quote Basis", await page.evaluate(() => state.lineItems.map((row) => ({ id: row.source_basis_line_id, quantity: Number(row.quantity), unit: row.unit }))),
    { only: (entry) => !entry.line.note && entry.line.quantity !== null && !editedInOutput(entry), fields: sizes });
  await toOutput(page);
  check("first Confirm", await screenRows(page), { only: (entry) => !editedInOutput(entry), fields: sizes });
  // Each catalogue row shows its reference price, whatever its name holds.
  const unread = await page.evaluate(() => [...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")]
    .filter((tr) => state.outputRows[Number(tr.dataset.outputRow)].pricing_authority?.variant === "catalog"
      && tr.querySelector('[data-output-label^="Reference price"]').innerText.includes("Unavailable")).map((tr) => tr.innerText));
  assert(!unread.length, "a catalogue row shows no reference price", unread);

  page = await reopen(sessionId, "output");
  for (const [id, step] of steps("output")) await editOutput(page, id, step);
  await idle(page);
  await page.locator("#outputSidePanel").screenshot({ path: path.join(run.runRoot, "output.png") });
  check("Output", await screenRows(page));
  check("saved Output rows", await savedRows(sessionId, "outputRows"));
  check("saved line items", await savedRows(sessionId, "lineItems"));

  page = await reopen(sessionId, "output");
  for (const [id, step] of steps("finish")) await editOutput(page, id, step);
  check("reopened", await screenRows(page));
  await page.locator("#outputSortMode").selectOption("name");
  check("sorted by name", await screenRows(page));
  await priceOpenRows(page);
  checkWorkbook("workbook", await download(page, "source.xlsx"));

  await toDashboard(page);
  await page.locator(`#dashboardSessionsList [data-quote-session-id="${sessionId}"]`).click();
  await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
  await page.waitForFunction((id) => !appIsBusy() && !state.quoteSessionRestoreBusy && state.activeAppView === "dashboard"
    && state.dashboardActiveSessionId && state.dashboardActiveSessionId !== id, sessionId, { timeout: 90000 });
  const copyId = await page.evaluate(() => state.dashboardActiveSessionId);
  page = await reopen(copyId, "output");
  // A copy prices its rows afresh and asks again for one whose size was changed in Output only; its size is kept.
  check("copy", await screenRows(page), { fields: ["quantity", "unit", "description"] });
  await priceOpenRows(page);
  checkWorkbook("copy's workbook", await download(page, "copy.xlsx"));

  // Back to Quote Basis and Confirm again: every line is read once more. Cases edited in Output are left out: this
  // Confirm sets them back to their Quote Basis size, so it says nothing about the size typed in Output.
  page = await reopen(sessionId, "basis");
  await toOutput(page);
  check("second Confirm", await screenRows(page), { only: (entry) => !editedInOutput(entry) });
  assert(!wrong.length, "a confirmed size did not reach every output");
  run.finish(result);
} catch (error) {
  if (wrong.length) console.error("Wrong so far: " + JSON.stringify(wrong, null, 1));
  run.fail(error);
} finally {
  await run.close();
}
