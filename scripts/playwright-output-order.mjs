// A row staff give another section in Output moves there at once, and the Excel has the rows in the same order: after the
// change, in the quote opened again, in its copy and after the next Confirm. A row of the price list too, and each section's
// heading is printed once, in the PDF as well. Staff stay on the row that moved (#445 row 60).
// Synthetic data, no paid AI. Run it: node scripts/playwright-output-order.mjs.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const run = new SyntheticQuoteRun("output-order"), staff = new OutputStaff(run);
// The analysis has the sections in another order than the list.
const LINES = [
  { id: "door", section: "Bespoke Works", text: "Hidden storage door", quantity: 2, unit: "nos" },
  { id: "counter", section: "Bespoke Works", text: "Reception counter with timber top", quantity: 1, unit: "nos" },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 4, unit: "nos", keyword: "synthetic-rentals-synthetic-cafe-chair" },
  { id: "rug", section: "Synthetic Rentals", text: "Woven rug", quantity: 4, unit: "nos" },
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 10, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "vinyl", section: "Synthetic Floors", text: "sqm synthetic vinyl floor finish", quantity: 10, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish" },
];
const FEE = "standard-project-management-fee", WASTE = "standard-waste-disposal";

try {
  await run.start(cannedDraft(LINES), { storage: "sqlite" });
  await run.seedDatabase();
  const page = await run.signedInPage({ device: { viewport: { width: 1280, height: 600 } } }), flow = new QuoteFlow(run, page);
  const onScreen = () => page.evaluate(() => [...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")]
    .map((row) => state.outputRows[Number(row.dataset.outputRow)].source_basis_line_id));
  const headings = async () => (await flow.output()).rows.map(([section]) => section).filter((section, index, all) => section !== all[index - 1]);
  const check = async (order, when) => {
    same(await onScreen(), order, "Output does not have the rows in their sections " + when);
    const [excel, shown] = [await flow.excel(), await headings()];
    await flow.checkExcelIsOutput(excel);
    same((await flow.readFile("xlsx", excel)).sections.map((section) => section.title), shown, "the Excel's headings are not Output's sections " + when);
    same(shown.length, new Set(shown).size, "a heading is printed twice " + when);
  };
  const typeSection = async (id, section, key) => {
    const cell = page.locator(`#pricingMatchesBody tr[data-output-row="${await staff.outputIndex(page, id)}"] [data-output-edit-field="section"]`);
    await cell.click();
    await page.locator("[data-output-editor-field]").fill(section);
    await page.keyboard.press(key);
  };
  // The cell the keyboard is on: whose row, which cell, what the row's section reads, and whether staff can see it.
  const focused = () => page.evaluate(() => {
    const cell = document.activeElement.closest("[data-output-edit-field]"), box = cell?.getBoundingClientRect();
    const row = cell && state.outputRows[Number(cell.dataset.outputRow)];
    return row ? [row.source_basis_line_id, cell.dataset.outputEditField, row.section, box.top >= 0 && box.bottom <= innerHeight] : null;
  });

  await run.buildToBasis(page);
  await staff.toOutput(page);
  // The unlisted rows have no price of the list, which another section would end.
  for (const id of ["carpet", "vinyl", "chair", "rug", "door", "counter"]) await staff.typeInOutput(page, id, "unit_price_override", "20", { saved: false });
  await staff.idle(page);
  same(await onScreen(), ["carpet", "vinyl", "chair", "rug", "door", "counter", FEE, WASTE], "Output does not start in the list's order");

  // Into a listed section: after that section's listed rows. The row is far down the page; staff go up with it.
  await typeSection("door", "Synthetic Floors", "Enter");
  same(await focused(), ["door", "section", "Synthetic Floors", true], "staff are not on the row that moved");
  await staff.idle(page);
  same(await onScreen(), ["carpet", "vinyl", "door", "chair", "rug", "counter", FEE, WASTE], "the row did not move to its section");

  // Tab goes on in the row's new place, and the words typed there are kept.
  await typeSection(WASTE, "Synthetic Rentals", "Tab");
  same(await focused(), [WASTE, "description", "Synthetic Rentals", true], "Tab does not go on in the row that moved");
  // A row of the list goes to another section of it, and back to its own place with its own section.
  await typeSection("carpet", "Synthetic Rentals", "Enter");
  same(await onScreen(), ["vinyl", "door", "chair", "carpet", "rug", WASTE, "counter", FEE], "a row of the list did not move to its section");
  await typeSection("carpet", "Synthetic Floors", "Enter");
  await typeSection("door", "Bespoke Works", "Enter");
  same(await onScreen(), ["carpet", "vinyl", "chair", "rug", WASTE, "door", "counter", FEE], "the rows are not back where they stood");
  await typeSection("door", "Synthetic Floors", "Enter");
  await typeSection("carpet", "Synthetic Rentals", "Enter");
  // A section that no list has: with the other rows of that title, or after all rows.
  await typeSection("rug", "Meeting corner", "Enter");
  await typeSection("chair", "Bespoke Works", "Enter");
  await staff.typeInOutput(page, "door", "quantity", "3");
  const moved = ["vinyl", "door", "carpet", WASTE, "chair", "counter", FEE, "rug"];
  await check(moved, "after rows were given other sections");
  same((await flow.readFile("pdf", await flow.pdf())).sections.map((section) => section.title), await headings(), "the PDF's headings are not Output's sections");

  const id = await flow.quoteId();
  await flow.toDashboard();
  await run.openDashboardQuote(page, id);
  await run.openPanel(page, "output");
  await check(moved, "in the quote opened again");
  await run.openDashboardQuote(page, await staff.duplicate(page, id));
  await run.openPanel(page, "output");
  await check(moved, "in a copy");
  await run.openPanel(page, "basis");
  await staff.toOutput(page);
  await check(moved, "after the next Confirm");
  assert(await page.evaluate(() => state.outputRows.find((row) => row.source_basis_line_id === "door").quantity) == 3, "what was typed on a moved row is gone");
  run.finish({});
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
