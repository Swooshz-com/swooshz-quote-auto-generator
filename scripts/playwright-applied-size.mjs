// Known details Apply with a floor area, through Confirm to the workbook: lines whose words start with the booth's
// size keep their quantity, unit and match, the whole-floor line takes the applied area, and the booth profile
// under Detected booth states only that area. Then prices typed on the two service rows, on a quote and on its copy: Apply,
// Confirm, Reset Draft on Quote Basis and Confirm leave them in the workbook (#445). Then Apply on three full-floor lines, one
// changed by staff before: what the page says of each and of the booth. Synthetic data, a fake AI reply, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { spawnSync } from "node:child_process";
import path from "node:path";

const run = new SyntheticQuoteRun("applied-size");
const staff = new OutputStaff(run);
const LINES = [
  { id: "as-carpet", section: "Synthetic Floors", text: "36 sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile", after: 93 },
  { id: "as-table", section: "Synthetic Rentals", text: "6m x 6m booth round table, white", quantity: 2, unit: "nos", keyword: "synthetic-rentals-synthetic-round-table", after: 2 },
  { id: "as-structure", section: "Synthetic Structure", text: "6m x 6m booth structure in system panel", quantity: 1, unit: "lot", keyword: "", after: 1 },
];
const PROFILE = { id: "as-profile", section: "Synthetic Floors", text: "6m x 6m booth footprint, corner" };
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const sections = [...new Set(LINES.map((line) => line.section))];
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [],
  project: { booth_width: 6, booth_depth: 6, staff_booth_size: { booth_width: null, booth_depth: null, booth_area_sqm: 93, stated: "clear" } },
  quote_basis_sections: sections.map((title) => ({ id: slug(title), title, lines: [
    ...LINES.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => ({ id, tag: "Include", text, quantity, unit, confidence_pct: 90, pricing_keyword: keyword })),
    ...(PROFILE.section === title ? [{ id: PROFILE.id, tag: "Confirm", text: PROFILE.text, quantity: null, unit: null, confidence_pct: 90, pricing_keyword: "" }] : []),
  ] })),
  line_items: LINES.map(({ id, section, text, quantity, unit, keyword }) => ({ source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };
const held = (page) => page.evaluate((ids) => Object.fromEntries(ids.map((id) => {
  const line = state.quoteBasisSections.flatMap((section) => section.lines || []).find((entry) => entry.id === id);
  const row = state.lineItems.find((entry) => entry.source_basis_line_id === id);
  return [id, { line: [Number(line?.quantity), line?.unit], row: [Number(row?.quantity), row?.unit], variant: row?.pricing_authority?.variant }];
})), LINES.map((line) => line.id));
const detected = async (page) => (await page.locator("#basisReviewSurface .basis-visual-display").allInnerTexts()).join(" ").replace(/\s+/g, " ");
const check = async (page, stage, floor) => {
  const now = await held(page);
  for (const { id, quantity, unit, keyword } of LINES) {
    const size = [id === "as-carpet" ? floor : quantity, unit];
    assert(JSON.stringify([now[id].line, now[id].row, now[id].variant]) === JSON.stringify([size, size, keyword ? "catalog" : "none"]),
      stage + ": the line no longer reads as drafted", { id, ...now[id], expected: size });
  }
  const profile = await detected(page);
  assert(profile.includes(`${floor === 93 ? "93 sqm" : "6m x 6m"} booth footprint, corner`), stage + ": Detected booth does not state the booth's size", profile);
  assert(floor !== 93 || !profile.includes("6m x 6m"), stage + ": Detected booth still states the replaced size", profile);
};
const applySize = async (page) => {
  await page.locator('#basisReviewSurface [data-known-details-size="apply"]').click();
  await page.locator("#basisReviewSurface [data-known-details-size-proposal]").waitFor({ state: "detached" });
};
const workbookRow = (file) => {
  const read = spawnSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"), ["-c",
    "import sys,zipfile,re,html,json; z=zipfile.ZipFile(sys.argv[1]); print(json.dumps([[html.unescape(v) for v in re.findall(r'<(?:v|t)[^>]*>([^<]*)<', row)] for n in z.namelist() if 'worksheets/sheet' in n for row in re.findall(r'<row .*?</row>', z.read(n).decode('utf8'), re.S)]))", path.join(run.runRoot, file)],
  { encoding: "utf8", maxBuffer: 1 << 26 });
  assert(read.status === 0, "the workbook cannot be read", read.stderr);
  return (words) => JSON.parse(read.stdout).find((cells) => cells.some((cell) => cell.includes(words)));
};
// The fee as 2 x 500 and waste disposal as 1 lot x 120, typed in Output.
const TYPED = [["standard-project-management-fee", "quantity", "2"], ["standard-project-management-fee", "unit_price_override", "500"],
  ["standard-waste-disposal", "unit", "lot"], ["standard-waste-disposal", "unit_price_override", "120"], ["as-structure", "unit_price_override", "40"]];
const typedServicePrices = async () => {
  const page = await run.signedInPage({ address: "198.51.100.1" });
  await run.buildToBasis(page, { knownDetails: "Booth is 93 sqm" });
  await staff.toOutput(page);
  for (const [id, field, value] of TYPED) await staff.typeInOutput(page, id, field, value, { saved: false });
  await staff.idle(page);
  const quoteId = await page.evaluate(() => state.quoteSessionId);
  const copyId = await staff.duplicate(page, quoteId);
  await page.context().close();
  const toWorkbook = async (name, id, address) => {
    const own = await run.signedInPage({ address });
    await run.openDashboardQuote(own, id);
    await run.openPanel(own, "basis");
    await applySize(own);
    await staff.toOutput(own);
    await run.openPanel(own, "basis");
    await own.locator("#resetQuoteBasisButton").click();
    await own.locator("#confirmResetDraftButton").click();
    await staff.toOutput(own);
    await staff.downloadExcel(own, name + ".xlsx");
    const row = workbookRow(name + ".xlsx");
    const [fee, waste] = [row("Lump sum for project management"), row("Waste disposal / Recycling")];
    assert(fee?.includes("2 nos") && fee.some((cell) => Number(cell) === 1000), name + ": the workbook lost the fee typed as 2 x 500", fee);
    assert(waste?.includes("1 lot") && waste.some((cell) => Number(cell) === 120), name + ": the workbook lost waste disposal typed as 1 lot x 120", waste);
    await own.context().close();
    return { fee, waste };
  };
  const [quote, copy] = await Promise.all([toWorkbook("quote", quoteId, "198.51.100.2"), toWorkbook("copy", copyId, "198.51.100.3")]);
  return { quote, copy };
};

const appliedThroughToWorkbook = async () => {
  let page = await run.signedInPage();
  await run.buildToBasis(page, { knownDetails: "Booth is 93 sqm" });
  await check(page, "analysed", 36);
  await applySize(page);
  await check(page, "applied", 93);
  const sessionId = await page.evaluate(() => state.quoteSessionId);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 20000 });
  await page.context().close();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, sessionId);
  await run.openPanel(page, "basis");
  await check(page, "reopened in another browser", 93);
  await page.locator("#analyseAgainButton").click();
  const again = page.locator("#analysisConfirmStartButton");
  await again.waitFor({ state: "visible", timeout: 10000 });
  await again.click();
  await page.waitForFunction(() => appIsBusy(), null, { timeout: 20000 }).catch(() => {});
  await run.basisReady(page);
  await check(page, "analysed again", 93);
  await run.tickOpenLines(page);
  // The unmatched line is kept with its own price, as an AI proposal.
  const keep = await run.basisControl(page, "as-structure", ':is([data-basis-tag="Include"], [data-basis-tag="Custom"])');
  if (await keep.count()) await keep.click();
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
  const index = await page.evaluate(() => state.outputRows.findIndex((row) => row.source_basis_line_id === "as-structure"));
  await page.locator(`tr[data-output-row="${index}"] [data-output-edit-field="unit_price_override"]`).click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill("500");
  await editor.press("Enter");
  await page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 20000 });
  const output = await page.evaluate(() => Object.fromEntries(state.outputRows.map((row) => [row.source_basis_line_id, [Number(row.quantity), row.unit, effectiveOutputUnitPrice(row)]])));
  for (const [id, expected] of Object.entries({ "as-carpet": [93, "sqm", 14.4], "as-table": [2, "nos", 15], "as-structure": [1, "lot", 500] })) {
    assert(JSON.stringify(output[id]) === JSON.stringify(expected), "Output: the line no longer reads as drafted", { id, output: output[id], expected });
  }
  assert(!("as-profile" in output), "the booth profile reached Output", output);
  const download = page.waitForEvent("download", { timeout: 90000 });
  await page.locator("#sideDownloadButton").click();
  const workbook = path.join(run.runRoot, "applied.xlsx");
  await (await download).saveAs(workbook);
  const row = workbookRow("applied.xlsx");
  const exported = { structure: row("booth structure in system panel"), carpet: row("synthetic carpet tile") };
  assert(exported.structure?.includes("1 lot") && exported.structure.includes("500.0"), "the workbook does not hold the line as drafted", exported);
  assert(exported.carpet?.includes("93 sqm"), "the workbook does not hold the applied area", exported);
  return exported;
};

// A booth of 8m x 9m whose floor area staff give as 96 sqm. Two lines say the size in their words; the third is the whole
// floor by its quantity alone, and staff type another size on it before Apply.
const FLOOR = [
  { id: "fl-carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile throughout the 8m x 9m floor", quantity: 72, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile", applied: 96 },
  { id: "fl-platform", section: "Synthetic Floors", text: "Raised platform to the full 8m x 9m floor", quantity: 72, unit: "sqm", keyword: "", applied: 96 },
  { id: "fl-vinyl", section: "Synthetic Floors", text: "sqm synthetic vinyl floor finish", quantity: 72, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish", typed: 80, applied: 80 },
  { id: "fl-graphic", section: "Synthetic Graphics", text: "sqm synthetic printed wall graphic", quantity: 12, unit: "sqm", keyword: "synthetic-graphics-synthetic-printed-wall-graphic", applied: 12 },
];
const floorScenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [],
  project: { booth_width: 8, booth_depth: 9, staff_booth_size: { booth_width: null, booth_depth: null, booth_area_sqm: 96, stated: "clear" } },
  quote_basis_sections: ["Synthetic Floors", "Synthetic Graphics"].map((title) => ({ id: slug(title), title, lines: [
    ...FLOOR.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => ({ id, tag: "Include", text, quantity, unit, confidence_pct: 90, pricing_keyword: keyword })),
    ...(title === "Synthetic Floors" ? [{ id: "fl-profile", tag: "Confirm", text: "8m x 9m booth footprint, corner", quantity: null, unit: null, confidence_pct: 90, pricing_keyword: "" }] : []),
  ] })),
  line_items: FLOOR.map(({ id, section, text, quantity, unit, keyword }) => ({ source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };
const NOTE = "Booth size from Known details is 96 sqm, but the AI analysis used 72 sqm, so 2 full-floor lines were resized to match and 1 full-floor line kept the change staff made. Check the other area-based quantities before generating.";
const staffChangeKept = async (page) => {
  await run.buildToBasis(page, { knownDetails: "Booth is 96 sqm" });
  const shown = () => page.evaluate((ids) => Object.fromEntries(ids.map((id) => {
    const row = document.querySelector(`#basisReviewSurface li[data-basis-key="${id}"]`);
    return [id, { words: row.querySelector(".basis-line-text").innerText.replace(/\s+/g, " ").trim(), size: row.querySelector(".basis-quantity-text").innerText.trim() }];
  })), FLOOR.map((line) => line.id));
  const drafted = await shown();
  assert(/Booth size update/i.test(await page.locator("#basisReviewSurface [data-known-details-size-proposal]").innerText())
    && JSON.stringify(await page.locator("#basisReviewSurface [data-known-details-size]").allInnerTexts()) === '["Discard","Apply"]'
    && FLOOR.every(({ id, quantity }) => drafted[id].size === `${quantity} sqm`), "the booth size is not offered on the drafted lines", drafted);
  const { id: typedId, typed } = FLOOR.find((line) => line.typed);
  await (await run.basisControl(page, typedId, "[data-basis-quantity-edit]")).click();
  const box = page.locator("#basisReviewSurface .basis-quantity-text input").first();
  await box.fill(String(typed));
  await box.press("Enter");
  await staff.idle(page);
  await applySize(page);
  await staff.idle(page);
  const applied = async (stage) => {
    const [lines, booth] = [await shown(), await detected(page)];
    for (const { id, text, applied: size } of FLOOR) {
      assert(lines[id].size === `${size} sqm`, `${stage}: the line does not show ${size} sqm`, { id, ...lines[id] });
      assert(!lines[id].words.includes("8m x 9m") && (!text.includes("8m x 9m") || lines[id].words.includes("96 sqm")), `${stage}: the line's words do not give the applied size`, { id, ...lines[id] });
    }
    assert(booth.includes("96 sqm booth footprint, corner") && !booth.includes("8m x 9m"), `${stage}: Detected booth does not state the applied size`, booth);
    assert(booth.includes(NOTE), `${stage}: Detected booth does not count the lines that were resized and the one staff changed`, booth);
  };
  await applied("applied");
  const sessionId = await page.evaluate(() => state.quoteSessionId);
  await staff.toDashboard(page);
  await run.openDashboardQuote(page, sessionId);
  await run.openPanel(page, "basis");
  await applied("reopened");
  await staff.toOutput(page);
  const output = await page.evaluate(() => Object.fromEntries([...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")].map((row) => {
    const cell = (label) => [...row.querySelectorAll("td")].find((item) => item.dataset.outputLabel.startsWith(label)).innerText.replace(/\s+/g, " ").trim();
    return [state.outputRows[Number(row.dataset.outputRow)].source_basis_line_id, { words: cell("Description"), size: `${cell("Quantity")} ${cell("Unit")}` }];
  })));
  for (const { id, text, applied: size } of FLOOR) {
    assert(output[id]?.size === `${size} sqm` && !output[id].words.includes("8m x 9m") && (!text.includes("8m x 9m") || output[id].words.includes("96 sqm")),
      "Output does not hold the line as Apply left it", { id, ...output[id], expected: size });
  }
  await page.context().close();
  return output;
};

try {
  await run.start(floorScenario);
  const floorLines = await staffChangeKept(await run.signedInPage({ address: "198.51.100.4" }));
  await run.setScenario(scenario);
  // Two staff at once, each with quotes of their own.
  const [exported, servicePrices] = await Promise.all([appliedThroughToWorkbook(), typedServicePrices()]);
  run.finish({ floorLines, exported, servicePrices });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
