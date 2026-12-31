// Confirm Quotation Basis pressed again keeps what staff typed in Output (#445). Every kind of row, each changed in
// another way, reads the same after another Confirm, after a reload and on a duplicate. Where the Quote Basis line itself
// changed since the last Confirm (its size, its unit, its words, its item, or the booth size from Known details), the
// new basis wins for what changed and Output names the lines whose typing it replaced; a line X'd leaves Output and one
// ticked in arrives priced. A line X'd, confirmed out and ticked back in has what was typed in its row again, a row deleted
// in Output stays out, and an Included row the live release saved without its price record stays Included.
// With Load and without. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { copiedQuoteStateDifferences } from "./lib/copied-quote-state.mjs";
import { OUTPUT_EDITS, OutputStaff, PRICE_TYPED_FIRST, editedLines, editedRows, priceAfterEdit } from "./lib/output-row-edits.mjs";
import fs from "node:fs/promises";
import path from "node:path";

// Parts, each on a server of its own: the app takes at most 30 quote saves a minute from one person.
const PARTS = ["rowsLoaded", "rowsUnloaded", "basisLoaded", "basisUnloaded", "reopenedLoaded", "reopenedUnloaded", "returnedLoaded", "returnedUnloaded"];
const part = process.argv[2];
assert(PARTS.includes(part), "name a part: " + PARTS.join(", "), part);
const loadCompany = part.endsWith("Loaded");
const run = new SyntheticQuoteRun("confirm-again-" + part);
const staff = new OutputStaff(run);
const { downloadExcel, duplicate, idle, priceOpenRows, quoteOnScreen, toOutput, typeInOutput } = staff;
const result = {};

const type = async (page, lineId, edits) => { for (const [field, value] of edits) await typeInOutput(page, lineId, field, value, { saved: false }); };
// What Output says above its rows. Asking for a price or another detail is said by row number, as after every edit.
const replacedNotice = (page) => page.evaluate(() => [...document.querySelectorAll("#pricingReviewMessages .message")]
  .map((message) => message.textContent.trim()).filter((text) => text.startsWith("Quote Basis changed")).join(" "));
const confirmAgain = async (page) => {
  await run.openPanel(page, "basis");
  await toOutput(page);
  return { output: (await quoteOnScreen(page)).output, notice: await replacedNotice(page) };
};
const reload = async (page) => {
  await idle(page);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionRestoreBusy && !appIsBusy()
    && Boolean(state.headerLogo?.data_url), null, { timeout: 60000 });
};
const differences = (expected, output) => Object.fromEntries([...new Set([...Object.keys(expected), ...Object.keys(output)])]
  .filter((id) => JSON.stringify(expected[id]) !== JSON.stringify(output[id]))
  .map((id) => [id, `${JSON.stringify(expected[id])} > ${JSON.stringify(output[id])}`]));

const STANDARD_EDITS = [["standard-project-management-fee", [["description", "Project management, two site visits"], ["unit_price_override", "80"]]],
  ["standard-waste-disposal", [["quantity", "2"]]]];

async function rows() {
  const page = await run.signedInPage();
  await run.buildToBasis(page, { loadCompany });
  await toOutput(page);
  const confirmed = (await quoteOnScreen(page)).output;
  for (const line of editedLines) await type(page, line.id, [...(line.hand ? [["unit_price_override", PRICE_TYPED_FIRST]] : []), ...OUTPUT_EDITS[line.edit]]);
  for (const [id, edits] of STANDARD_EDITS) await type(page, id, edits);
  await idle(page);
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  const typed = (await quoteOnScreen(page)).output;
  const wrongPrices = priceAfterEdit(typed);
  assert(!Object.keys(wrongPrices).length, "a price typed before the row's words, section or unit is not right after them: " + Object.keys(wrongPrices).join(", "), wrongPrices);
  const check = (stage, { output, notice = "" }) => {
    const lost = differences(typed, output);
    assert(!Object.keys(lost).length && !notice, stage + " changed what staff typed in Output: " + Object.keys(lost).join(", "), { lost, notice });
  };
  check("Confirm again", await confirmAgain(page));
  await reload(page);
  check("A reload", await quoteOnScreen(page));
  check("A third Confirm", await confirmAgain(page));
  const copyId = await duplicate(page, sourceId);
  await run.openDashboardQuote(page, copyId);
  check("Confirm again on a duplicate", await confirmAgain(page));
  // The server takes every price the kept rows show: with the open ones priced too, Excel downloads.
  await priceOpenRows(page);
  await downloadExcel(page, "confirmed-again.xlsx");
  // Reset Draft on Output still goes back to the rows as Quote Basis gives them, not to what was typed.
  await page.locator("#resetOutputButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await idle(page);
  const reset = (await quoteOnScreen(page)).output;
  const words = (output) => Object.fromEntries(Object.entries(output).map(([id, row]) => [id, row.slice(3, 7)]));
  const notReset = differences(words(confirmed), words(reset));
  assert(!Object.keys(notReset).length, "Reset Draft on Output does not go back to the confirmed rows", notReset);
  result.rows = { source: sourceId, copy: copyId, rows: Object.keys(typed).length };
}

// Each line: what staff type in Output, then what changes in Quote Basis, then what Output must show. `named` is what
// the message says was replaced.
const LINES = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm",
    typed: [["quantity", "40"], ["unit_price_override", "41.5"]], now: { quantity: 93, price: 41.5 }, named: "Quantity" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos",
    typed: [["description", "Warm white spotlights along the fascia"], ["quantity", "9"], ["unit_price_override", "41.5"]],
    now: { description: "Warm white spotlights along the fascia", quantity: 9, price: 41.5 } },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 4, unit: "nos",
    typed: [["unit_price_override", "41.5"]], basis: { quantity: "10" }, now: { quantity: 10, price: 41.5 } },
  // Says more than its catalogue item, as an analysis may write it: a duplicate made before Confirm takes its price too.
  { id: "table", section: "Synthetic Rentals", text: "nos. synthetic round table, white top", item: "nos. synthetic round table", quantity: 2, unit: "nos",
    typed: [["quantity", "7"]], basis: { quantity: "5" }, now: { quantity: 5, variant: "catalog" }, named: "Quantity" },
  { id: "cabinet", section: "Synthetic Rentals", text: "nos. synthetic storage cabinet", quantity: 3, unit: "nos",
    typed: [["description", "Lockable cabinets, white"], ["quantity", "6"], ["section", "Front Counter"]], basis: { quantity: "8" },
    now: { description: "Lockable cabinets, white", section: "Front Counter", quantity: 8, price: null }, named: "Quantity" },
  { id: "mural", section: "Bespoke Works", text: "Hand painted mural", quantity: 2, unit: "nos",
    typed: [["description", "Mural, two coats"], ["unit_price_override", "500"]], basis: { text: "Hand painted mural with gold leaf" },
    now: { description: "Hand painted mural with gold leaf", quantity: 2, price: 500 }, named: "Description" },
  { id: "arch", section: "Bespoke Works", text: "Scented hedge arch", quantity: 3, unit: "nos",
    typed: [["description", "Hedge arch, scented"], ["unit_price_override", "300"]], basis: { text: "Scented hedge arch", unit: "sqm" },
    now: { description: "Hedge arch, scented", quantity: 3, unit: "sqm", price: null }, named: "Unit price" },
  { id: "banner", section: "Synthetic Graphics", text: "sqm synthetic hanging banner", quantity: 6, unit: "sqm",
    typed: [["description", "Banner over the aisle"], ["quantity", "12"]], basis: { text: "Woven rope ceiling" },
    now: { description: "Woven rope ceiling", quantity: 12, price: null }, named: "Description" },
  // Re's own rule: a typed price stays when the line becomes another item.
  { id: "graphic", section: "Synthetic Graphics", text: "sqm synthetic printed wall graphic", quantity: 14, unit: "sqm",
    typed: [["section", "Front Counter"], ["unit_price_override", "41.5"]], basis: { text: "Cork message wall" },
    now: { description: "Cork message wall", section: "Front Counter", quantity: 14, price: 41.5 } },
  // X'd and ticked back in before Confirm: the line is as it was.
  { id: "panel", section: "Synthetic Graphics", text: "nos. synthetic printed system panel", quantity: 4, unit: "nos",
    typed: [["description", "Printed panels, matt"], ["quantity", "5"], ["unit_price_override", "55"]], basis: { tag: ["Exclude", "Include"] },
    now: { description: "Printed panels, matt", quantity: 5, price: 55 } },
  { id: "decal", section: "Synthetic Graphics", text: "nos. synthetic counter decal", quantity: 6, unit: "nos",
    typed: [["description", "Logo decals"], ["unit_price_override", "20"]], basis: { tag: "Exclude" }, now: null },
  { id: "socket", section: "Synthetic Lighting And AV", text: "nos. synthetic socket point", quantity: 5, unit: "nos",
    excludedFirst: true, basis: { tag: "Include" }, now: { quantity: 5, variant: "catalog" } },
];
// A reopened quote whose Quote Basis changed shows the older Output until Confirm. What is typed there (`reopened`) was
// typed with the line as it is now, so it stays, also in a field the basis changed.
const REOPENED_LINES = [
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 3 inch", quantity: 7, unit: "nos",
    typed: [["quantity", "9"]], basis: { quantity: "12" }, reopened: [["quantity", "15"], ["description", "Small spotlights"]],
    now: { description: "Small spotlights", quantity: 15 } },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 4, unit: "nos",
    reopened: [["quantity", "6"]], now: { quantity: 6, variant: "catalog" } },
  { id: "table", section: "Synthetic Rentals", text: "nos. synthetic round table", quantity: 2, unit: "nos",
    typed: [["quantity", "7"]], deleted: true, now: null },
  { id: "sign", section: "Bespoke Works", text: "Carved timber sign", quantity: 2, unit: "nos",
    reopened: [["unit_price_override", "60"]], now: { quantity: 2, price: 60 } },
  { id: "rail", section: "Bespoke Works", text: "Brass handrail", quantity: 3, unit: "nos",
    typed: [["quantity", "6"]], basis: { quantity: "8" }, reopened: [["description", "Handrail, polished"]],
    now: { description: "Handrail, polished", quantity: 8 }, named: "Quantity" },
];
// Each line is X'd and confirmed out, then ticked back in and confirmed (`tag` is its tick): its row reads as staff typed it,
// never with the price they typed beside another size, unit or words. `basis` changes the line after the tick. A line with
// `remove` instead has its row deleted in Output: it stays out, unless its line changed or staff X'd and ticked it. The
// `aged` one only stays in Output, for the last step.
const RETURNED_LINES = [
  { id: "mural", section: "Bespoke Works", text: "Hand painted mural", quantity: 2, unit: "nos", tag: "Custom",
    typed: [["description", "Mural painter on site"], ["unit", "days"], ["quantity", "3"], ["unit_price_override", "500"]],
    now: { description: "Mural painter on site", quantity: 3, unit: "days", price: 500 } },
  { id: "sign", section: "Bespoke Works", text: "Carved timber sign", quantity: 2, unit: "nos", tag: "Custom",
    typed: [["description", "Timber sign, oiled"], ["unit_price_override", "60"]],
    now: { description: "Timber sign, oiled", quantity: 2, unit: "nos", price: 60 } },
  { id: "rail", section: "Bespoke Works", text: "Brass handrail", quantity: 3, unit: "nos", tag: "Custom",
    typed: [["quantity", "6"], ["unit_price_override", "70"]], basis: { quantity: "8" },
    now: { description: "Brass handrail", quantity: 8, unit: "nos", price: 70 }, named: "Quantity" },
  { id: "arch", section: "Bespoke Works", text: "Scented hedge arch", quantity: 3, unit: "nos", tag: "Custom",
    typed: [["unit", "days"], ["unit_price_override", "300"]], basis: { text: "Scented hedge arch", unit: "sqm" },
    now: { description: "Scented hedge arch", quantity: 3, unit: "sqm", price: null }, named: "Unit, Unit price" },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 4, unit: "nos", tag: "Include",
    typed: [["unit", "days"], ["unit_price_override", "41.5"]],
    now: { description: "nos. synthetic cafe chair", quantity: 4, unit: "days", price: 41.5 } },
  { id: "table", section: "Synthetic Rentals", text: "nos. synthetic round table", quantity: 2, unit: "nos", tag: "Include",
    typed: [["quantity", "7"]], now: { description: "nos. synthetic round table", quantity: 7, price: 15, variant: "catalog" } },
  { id: "cabinet", section: "Synthetic Rentals", text: "nos. synthetic storage cabinet", quantity: 3, unit: "nos", tag: "Include",
    typed: [["description", "Lockable cabinets, white"], ["unit_price_override", "Included"]],
    now: { description: "Lockable cabinets, white", quantity: 3, variant: "included" } },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos", aged: true,
    typed: [["description", "Warm white spotlights"], ["unit_price_override", "Included"]],
    now: { description: "Warm white spotlights", quantity: 8, variant: "included" } },
  { id: "banner", section: "Synthetic Graphics", text: "sqm synthetic hanging banner", quantity: 6, unit: "sqm", remove: true, now: null },
  { id: "bunting", section: "Bespoke Works", text: "Hand sewn bunting", quantity: 5, unit: "nos", remove: true, now: null },
  { id: "decal", section: "Synthetic Graphics", text: "nos. synthetic counter decal", quantity: 6, unit: "nos", remove: true,
    basis: { quantity: "9" }, now: { quantity: 9 }, named: "Deleted row" },
  { id: "socket", section: "Synthetic Lighting And AV", text: "nos. synthetic socket point", quantity: 5, unit: "nos", remove: true,
    basis: { tag: ["Exclude", "Include"] }, now: { quantity: 5 } },
];
// A line of the same quote that goes out twice: X'd and confirmed, ticked, `changed`, X'd and confirmed, ticked.
const TWICE_OUT = { id: "counter", section: "Bespoke Works", text: "Curved reception counter", quantity: 2, unit: "nos",
  typed: [["unit_price_override", "90"]], now: { quantity: 2, unit: "nos", price: 90 },
  changed: { text: "Curved reception counter", unit: "sqm" },
  after: { now: { description: "Curved reception counter", quantity: 2, unit: "sqm", price: null }, named: "Unit price" } };
RETURNED_LINES.push(TWICE_OUT);
for (const line of [...LINES, ...REOPENED_LINES, ...RETURNED_LINES]) {
  line.keyword = line.section === "Bespoke Works" ? "" : line.section.toLowerCase().replace(/[^a-z0-9]+/g, "-") + "-"
    + (line.item || line.text).replace(/^(?:sqm|nos\.) /, "").replace(/[^a-z0-9]+/g, "-");
}
const basisScenario = (list) => ({ basis_chat_reply: true, raw: {
  analysis_findings: [], blocking_clarification_questions: [],
  project: { booth_width: 6, booth_depth: 6, staff_booth_size: { booth_width: null, booth_depth: null, booth_area_sqm: 93, stated: "clear" } },
  quote_basis_sections: [...new Set(list.map((line) => line.section))].map((title) => ({ id: title.toLowerCase().replace(/[^a-z0-9]+/g, "-"), title,
    lines: list.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: list.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} });
const free = (page) => page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
const revise = async (page, id, reply) => {
  await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ tag: null, quantity: null, unit: null, ...reply }));
  const at = await (await run.basisControl(page, id, "[data-basis-quantity-edit]"))
    .evaluate((button) => [button.dataset.basisSection, button.dataset.basisLineIndex]);
  await page.locator(`#basisReviewSurface [data-revise-section="${at[0]}"][data-revise-line-index="${at[1]}"]`).first().click();
  await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#basisChatPrompt").fill("Change this line");
  await page.locator("#basisChatSendButton").click();
  await page.locator("#basisChatApplyButton:not([disabled])").waitFor({ state: "visible", timeout: 30000 });
  await page.locator("#basisChatApplyButton").click();
  await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
  await free(page);
};
// As staff do, the next change is made without waiting for this one to be saved: a run of changes is one save.
const changeBasis = async (page, id, { text, unit = null, tag, quantity }) => {
  if (text) await revise(page, id, { text, unit });
  else if (tag) for (const each of [tag].flat()) await run.tag(page, id, each);
  else {
    await (await run.basisControl(page, id, "[data-basis-quantity-edit]")).click();
    const box = page.locator("#basisReviewSurface .basis-quantity-input").first();
    await box.fill(quantity);
    await box.press("Enter");
    await free(page);
  }
};

const deleteRow = async (page, lineId) => {
  await page.locator(`[data-output-delete-row="${await staff.outputIndex(page, lineId)}"]`).click();
  await page.locator("#confirmOutputDeleteButton").click();
  await idle(page);
};

// What an Output row shows against what its line says it must (null: no row), or null when it is right.
const offFrom = (line, row) => {
  if (!line.now || !row) return Boolean(line.now) === Boolean(row) ? null : row || "no row";
  const [, variant, price, quantity, description, unit, section] = row;
  const now = { variant, price, quantity, description, unit, section };
  return Object.entries(line.now).some(([field, value]) => now[field] !== value) ? { expected: line.now, now } : null;
};

async function basis() {
  const page = await run.signedInPage();
  await run.buildToBasis(page, { loadCompany, knownDetails: "Booth is 93 sqm" });
  for (const line of LINES) if (line.excludedFirst) await run.tag(page, line.id, "Exclude");
  await toOutput(page);
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  for (const line of LINES) await type(page, line.id, line.typed || []);
  for (const [id, edits] of STANDARD_EDITS) await type(page, id, edits);
  await idle(page);
  const standard = (output) => JSON.stringify(STANDARD_EDITS.map(([id]) => output[id]));
  const standardTyped = standard((await quoteOnScreen(page)).output);

  await run.openPanel(page, "basis");
  for (const line of LINES) if (line.basis) await changeBasis(page, line.id, line.basis);
  await page.locator('#basisReviewSurface [data-known-details-size="apply"]').click();
  await page.locator("#basisReviewSurface [data-known-details-size-proposal]").waitFor({ state: "detached" });
  await idle(page);
  // What was typed waits for Confirm in the saved quote: it is there after a reload, and in a duplicate made now.
  await reload(page);
  const copyId = await duplicate(page, sourceId);
  // The copy holds what waits as its source does, without the source's prices.
  const [waiting, copied] = await Promise.all([sourceId, copyId].map((id) => run.record(id)));
  assert(waiting.draft_state.heldOutput?.rows?.length, "what staff typed in Output is not in the saved quote");
  const differs = copiedQuoteStateDifferences(waiting, copied).filter((difference) => difference.path.startsWith("draft_state.heldOutput"));
  assert(!differs.length, "the copy's waiting Output differs from its source's", differs);
  assert(!JSON.stringify(copied.draft_state.heldOutput).includes('"variant":"catalog"'), "the copy holds its source's catalogue prices");
  const check = (stage, { output, notice }, { named = true } = {}) => {
    const wrong = {};
    const note = (id, what) => { wrong[id] = what; };
    for (const line of LINES) {
      const off = offFrom(line, output[line.id]);
      if (off) note(line.id, off);
    }
    if (standard(output) !== standardTyped) note("standard services", { typed: standardTyped, now: standard(output) });
    const lineNotice = (line) => line.now && notice.includes(`"${output[line.id]?.[4]}" (${line.named}`);
    const wronglyNamed = LINES.filter((line) => Boolean(line.named && named) !== Boolean(lineNotice(line))).map((line) => line.id);
    if (wronglyNamed.length || (!named && notice)) note("message", { wronglyNamed, notice });
    assert(!Object.keys(wrong).length, stage + ": Output is not what staff typed with Quote Basis' changes: " + Object.keys(wrong).join(", "), wrong);
  };
  await run.openDashboardQuote(page, sourceId);
  check("Confirm after the basis changed", await confirmAgain(page));
  check("Confirm again", await confirmAgain(page), { named: false });
  // Reset Draft on Quote Basis takes the lines back, not what was typed in Output: lines it left as they were keep it.
  await run.openPanel(page, "basis");
  await page.locator("#resetQuoteBasisButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await idle(page);
  const reset = await confirmAgain(page);
  const shown = Object.fromEntries(Object.entries(reset.output).map(([id, [, , price, quantity, description]]) => [id, [description, quantity, price]]));
  const expected = { spotlight: ["Warm white spotlights along the fascia", 9, 41.5], panel: ["Printed panels, matt", 5, 55],
    chair: ["nos. synthetic cafe chair", 4, 41.5], table: ["nos. synthetic round table", 2, 15], mural: ["Hand painted mural", 2, 500] };
  assert(Object.entries(expected).every(([id, row]) => JSON.stringify(shown[id]) === JSON.stringify(row)),
    "Reset Draft on Quote Basis dropped what staff typed in Output", { shown, expected });
  await run.restartServer();
  const other = await run.signedInPage();
  await run.openDashboardQuote(other, copyId);
  check("Confirm on a duplicate made before it", await confirmAgain(other));
  await priceOpenRows(other);
  await downloadExcel(other, "basis-changed.xlsx");
  result.basis = { source: sourceId, copy: copyId };
}

async function reopened() {
  const page = await run.signedInPage();
  await run.buildToBasis(page, { loadCompany });
  await toOutput(page);
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  for (const line of REOPENED_LINES) await type(page, line.id, line.typed || []);
  await idle(page);
  await run.openPanel(page, "basis");
  for (const line of REOPENED_LINES) if (line.basis) await changeBasis(page, line.id, line.basis);
  await staff.toDashboard(page);
  await run.openDashboardQuote(page, sourceId);
  await run.openPanel(page, "output");
  for (const line of REOPENED_LINES) await type(page, line.id, line.reopened || []);
  for (const { id } of REOPENED_LINES.filter((line) => line.deleted)) await deleteRow(page, id);
  await idle(page);
  await reload(page);
  for (const [stage, named] of [["Confirm after typing in the reopened Output", true], ["Confirm again", false]]) {
    const { output, notice } = await confirmAgain(page);
    const wrong = Object.fromEntries(REOPENED_LINES.map((line) => [line.id, offFrom(line, output[line.id])]).filter(([, off]) => off));
    const message = named ? `"${output.rail?.[4]}" (Quantity)` : "";
    assert(!Object.keys(wrong).length && (named ? notice.includes(" for " + message + ".") : !notice),
      stage + ": Output is not what staff typed", { wrong, notice });
  }
  result.reopened = { source: sourceId };
}

async function returned() {
  const page = await run.signedInPage();
  await run.buildToBasis(page, { loadCompany });
  await toOutput(page);
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  for (const line of RETURNED_LINES) await type(page, line.id, line.typed || []);
  await idle(page);
  for (const { id } of RETURNED_LINES.filter((line) => line.remove)) await deleteRow(page, id);
  const back = RETURNED_LINES.filter((line) => line.tag);
  await run.openPanel(page, "basis");
  for (const { id } of back) await run.tag(page, id, "Exclude");
  // Out of two Confirms, and kept in the saved quote: a reload and a duplicate have it too.
  for (const stage of ["Confirm with the lines X'd", "Confirm again with the lines X'd"]) {
    const { output, notice } = await confirmAgain(page);
    const wrong = RETURNED_LINES.filter((line) => Boolean(output[line.id]) !== Boolean(line.aged || line === TWICE_OUT)).map((line) => line.id);
    assert(!wrong.length && !notice, stage + ": not only the rows X'd or deleted are out of Output", { wrong, notice });
  }
  const copyId = await duplicate(page, sourceId);
  await run.moveTo(page, "198.51.100.1");
  const tickBack = async (on) => {
    await run.openPanel(on, "basis");
    for (const { id, tag } of back) await run.tag(on, id, tag);
    await idle(on);
  };
  const check = (stage, { output, notice }, lines, named = true) => {
    const wrong = Object.fromEntries(lines.map((line) => [line.id, offFrom(line, output[line.id])]).filter(([, off]) => off));
    const names = lines.filter((line) => named && line.named).map((line) => `"${output[line.id]?.[4]}" (${line.named})`);
    const said = names.every((name) => notice.includes(name)) && (notice.match(/" \(/g) || []).length === names.length;
    assert(!Object.keys(wrong).length && said, stage + ": Output is not what staff typed: " + Object.keys(wrong).join(", "), { wrong, notice, names });
  };
  await run.openDashboardQuote(page, sourceId);
  // With Quote Basis changed and not confirmed, the reopened quote shows its last Output, without the lines out of it.
  const change = async (lines) => {
    for (const line of lines) await changeBasis(page, line.id, line.basis);
  };
  await run.openPanel(page, "basis");
  await change(RETURNED_LINES.filter((line) => line.basis?.quantity && !line.tag));
  await staff.toDashboard(page);
  await run.openDashboardQuote(page, sourceId);
  await tickBack(page);
  await change(RETURNED_LINES.filter((line) => line.basis && (line.tag || !line.basis.quantity)));
  await reload(page);
  check("The lines ticked back in", await confirmAgain(page), RETURNED_LINES);
  check("Confirm again", await confirmAgain(page), RETURNED_LINES, false);
  // Ticked back in, given another unit, then X'd again before Confirm: the price typed for the old unit is gone for good.
  await run.openPanel(page, "basis");
  await changeBasis(page, TWICE_OUT.id, { tag: "Exclude" });
  await confirmAgain(page);
  await run.openPanel(page, "basis");
  for (const change of [{ tag: "Custom" }, TWICE_OUT.changed, { tag: "Exclude" }]) await changeBasis(page, TWICE_OUT.id, change);
  assert(!(await confirmAgain(page)).output[TWICE_OUT.id], "a line X'd again before Confirm is in Output");
  await run.openPanel(page, "basis");
  await changeBasis(page, TWICE_OUT.id, { tag: "Custom" });
  check("A line changed, then X'd again before Confirm", await confirmAgain(page), [{ ...TWICE_OUT, ...TWICE_OUT.after }]);
  // Output's own Reset Draft brings the deleted rows back.
  await page.locator("#resetOutputButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await idle(page);
  const reset = (await quoteOnScreen(page)).output;
  assert(reset.banner && reset.bunting, "Reset Draft on Output does not bring back a row deleted there", Object.keys(reset));
  await run.restartServer();

  // The live release gave a re-worded Included row its line's words back when Confirm was pressed again, still Included but
  // without its price record. Saved like that, it can be confirmed: the row stays Included and never shows the catalogue price
  // this quote holds for it.
  const aged = await run.signedInPage();
  await run.openDashboardQuote(aged, sourceId);
  const { id: agedId } = RETURNED_LINES.find((line) => line.aged);
  await aged.evaluate((lineId) => {
    for (const list of ["outputRows", "originalOutputRows", "lineItems"]) {
      state[list] = state[list].map((row) => {
        if (row.source_basis_line_id !== lineId) return row;
        const included = { ...row, description: row.catalog_description, price_mode: "Included", unit_price_override: "", pricing_basis_amount: null };
        return { ...included, pricing_authority: buildPricingAuthority("historical", included) };
      });
    }
    queueQuoteSessionDraftStateSave({ quoteGenerated: true });
  }, agedId);
  await idle(aged);
  await reload(aged);
  for (const stage of ["Confirm", "Confirm again"]) {
    const row = (await confirmAgain(aged)).output[agedId];
    assert(row?.[0] === "Included" && row[2] === null, stage + " on an Included row without its price record", row);
  }

  const other = await run.signedInPage();
  await run.openDashboardQuote(other, copyId);
  await tickBack(other);
  check("The lines ticked back in on a duplicate", await confirmAgain(other), RETURNED_LINES.filter((line) => !line.basis));
  await priceOpenRows(other);
  await downloadExcel(other, "returned.xlsx");
  result.returned = { source: sourceId, copy: copyId };
}

const [scenario, steps] = part.startsWith("rows") ? [editedRows, rows]
  : part.startsWith("basis") ? [basisScenario(LINES), basis]
    : part.startsWith("reopened") ? [basisScenario(REOPENED_LINES), reopened] : [basisScenario(RETURNED_LINES), returned];
try {
  await run.start(scenario);
  await steps();
  run.finish({ ...result, saves: run.saves.totals() });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
