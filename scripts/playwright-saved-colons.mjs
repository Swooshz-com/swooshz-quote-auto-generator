// A quote saved while a colon before a number became a space ("22 00", "1 50") opens, keeps its prices and its "Price to be
// discussed", asks for nothing new at Confirm, and its Excel says what it said (#334 row 57). A price typed on words with two
// colons before a number stays, and so does one typed before those words (#334 row 84). Every step in the real page.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { spawnSync } from "node:child_process";
import path from "node:path";

const run = new SyntheticQuoteRun("saved-colons");
const section = "Synthetic Structures";
const NAMES = ["1:50 synthetic site model", "synthetic zone: 4 divider"];
const catalogueItems = NAMES.map((description, index) => ({ id: "synthetic-structures-colon-" + index, section, description, unit_hint: "nos",
  sale_unit_price: 40 + index, internal_cost: 40 + index, gst_multiplier: 1, markup_multiplier: 1, remarks: [], aliases: [], extra_values: [],
  match_terms: [], object_families: [], category_order: 90, item_order: index, default_quantity: 1, default_quote_amount: 40 + index }));
const lines = [
  ...NAMES.map((text, index) => ({ id: "listed" + index, text, quantity: 2, unit: "nos", pricing_keyword: "synthetic-structures-colon-" + index })),
  { id: "later", text: "Bespoke access crew from 22:00", quantity: 3, unit: "nos", pricing_keyword: "" },
  { id: "typed", text: "Handmade display screen 16:9", quantity: 1, unit: "nos", pricing_keyword: "" },
];
const drafted = (lines) => ({ raw: { analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "s", title: section, lines: lines.map((line) => ({ tag: "Include", confidence_pct: 95, ...line })) }],
  line_items: lines.map(({ id, text, ...line }) => ({ source_basis_line_id: id, section, description: text, ...line })) } });
// Lines of no pricing reference, each with its words in the end and the price staff type on it. The last gets its words after its price.
const TWO_COLONS = { size: ["Size:: 3 m wall", "61"], open: ["Open:: 22:00", "72"], words: ["Gate:: 4 m wide", "83"] };

const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const toOutput = async (page) => {
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(page);
};
// A new quote of the AI's lines, every one of them ticked, in Output.
const newQuote = async (page) => {
  await run.buildToBasis(page);
  await run.tickOpenLines(page);
  // A line of the AI's own wording waits for its own tick.
  for (const id of await page.evaluate(() => state.quoteBasisSections.flatMap((entry) => entry.lines || [])
    .filter((line) => isPendingAiProposalLine(line)).map((line) => line.id))) await run.tag(page, id, "Custom");
  await toOutput(page);
  return page.evaluate(() => state.quoteSessionId);
};
// Staff type in a line's own cell in Output.
const type = async (page, line, field, value) => {
  const index = await page.evaluate((id) => state.outputRows.findIndex((row) => row.source_basis_line_id === id), line);
  const denomination = field === "unit_price_override" ? '[data-output-denomination="quote"]' : "";
  await page.locator(`tr[data-output-row="${index}"] [data-output-edit-field="${field}"]${denomination}`).first().click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill(value);
  await editor.press(field === "description" ? "Tab" : "Enter");
  await idle(page);
};
// What staff read of each line in Output, and what Confirm and the files still ask for.
const output = (page) => page.evaluate(() => ({ errors: outputRowsValid().errors,
  rows: Object.fromEntries([...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")].map((row) => [
    state.outputRows[Number(row.dataset.outputRow)].source_basis_line_id, row.innerText.replace(/\s+/g, " ").trim()])) }));
const excel = async (page, name) => {
  const [event] = await Promise.all([page.waitForEvent("download", { timeout: 60000 }), page.locator("#sideDownloadButton").click()]);
  const file = path.join(run.runRoot, name);
  await event.saveAs(file);
  await idle(page);
  const read = spawnSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"), ["-c",
    "import sys,zipfile,re,html,json; z=zipfile.ZipFile(sys.argv[1]); print(json.dumps([[html.unescape(v) for v in re.findall(r'<(?:v|t)[^>]*>([^<]*)<', row)] for n in z.namelist() if 'worksheets/sheet' in n for row in re.findall(r'<row .*?</row>', z.read(n).decode('utf8'), re.S)]))", file],
  { encoding: "utf8", maxBuffer: 1 << 26 });
  assert(read.status === 0, "the workbook cannot be read", read.stderr);
  return JSON.parse(read.stdout);
};
const same = (found, wanted, message) => assert(JSON.stringify(found) === JSON.stringify(wanted), message, { found, wanted });
const withoutColons = (value) => JSON.parse(JSON.stringify(value), (_key, text) => (typeof text === "string" ? text.replace(/:\s*(?=[0-9])/g, " ").replace(/ +/g, " ") : text));

try {
  await run.start(drafted(lines), { catalogueItems });
  let page = await run.signedInPage();
  await run.beforeKeptColons(true, page);
  const sessionId = await newQuote(page);
  await type(page, "typed", "unit_price_override", "75");
  const saved = { ...await output(page), excel: await excel(page, "saved.xlsx") };
  const words = Object.values(saved.rows).join("\n");
  for (const text of ["1 50 synthetic", "zone 4 divider", "from 22 00", "screen 16 9"]) assert(words.includes(text), "the quote was not saved as before", saved.rows);
  assert(saved.rows.later.includes("Price to be discussed") && !saved.errors.length, "the saved quote is not whole", saved);
  await page.context().close();
  await run.beforeKeptColons(false);

  await run.restartServer();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, sessionId);
  await page.waitForFunction(() => Boolean(state.headerLogo?.data_url), null, { timeout: 20000 });
  await run.openPanel(page, "output");
  const { excel: savedExcel, ...savedOutput } = saved;
  same(await output(page), savedOutput, "the opened quote reads otherwise in Output");
  same(await excel(page, "opened.xlsx"), savedExcel, "the opened quote's Excel says something else");

  // Confirm writes a listed item's name as the pricing reference holds it; nothing else changes.
  await run.openPanel(page, "basis");
  await toOutput(page);
  const again = await output(page);
  NAMES.forEach((name, index) => assert(again.rows["listed" + index].includes(name), "a listed item has not its own name", again.rows));
  same(withoutColons(again), withoutColons(savedOutput), "Confirm changed a price or asks for something new");
  same(withoutColons(await excel(page, "confirmed.xlsx")), withoutColons(savedExcel), "the Excel after Confirm says something else");

  await page.context().close();
  await run.setScenario(drafted(Object.entries(TWO_COLONS).map(([id, [text]]) => (
    { id, text: id === "words" ? "Folding gate" : text, quantity: 1, unit: "nos", pricing_keyword: "" }))));
  page = await run.signedInPage();
  const twoColons = await newQuote(page);
  for (const [id, [, price]] of Object.entries(TWO_COLONS)) await type(page, id, "unit_price_override", price);
  await type(page, "words", "description", TWO_COLONS.words[0]);
  const priced = async (when) => {
    const shown = await output(page);
    for (const [id, [text, price]] of Object.entries(TWO_COLONS)) {
      assert(shown.rows[id].includes(text) && shown.rows[id].includes(price + ".00"), "a typed price is gone " + when, shown.rows);
    }
    same(shown.errors, [], "a typed price is asked for again " + when);
    const printed = await excel(page, "two-colons.xlsx");
    for (const [text, price] of Object.values(TWO_COLONS)) {
      assert(printed.some((cells) => cells.includes(text) && cells.some((cell) => Number(cell) === Number(price))), "the Excel lacks a typed price " + when, { text, printed });
    }
    return shown.rows;
  };
  await priced("at once");
  await page.context().close();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, twoColons);
  await page.waitForFunction(() => Boolean(state.headerLogo?.data_url), null, { timeout: 20000 });
  await run.openPanel(page, "output");
  run.finish({ saved: saved.rows, again: again.rows, twoColons: await priced("in the opened quote") });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
