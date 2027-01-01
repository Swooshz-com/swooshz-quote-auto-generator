// What staff decided about a price holds up to the Excel's own cells: a list price chosen after a typed one, when its row is
// deleted and Reset Draft brings the line back (#445 row 69), a typed price through a booth size and Reset Draft (row 70), and
// the analysis' own line for a service whose standard row staff gave other words (row 72). Synthetic data, no paid AI.
// Run it: node scripts/playwright-prices-kept.mjs.
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const run = new SyntheticQuoteRun("prices-kept"), staff = new OutputStaff(run);
const CARPET = "sqm synthetic carpet tile", VINYL = "sqm synthetic vinyl floor finish";
const FEE = "standard-project-management-fee", OFFICE = "Site office, hired";
const draft = cannedDraft([
  { id: "carpet", section: "Synthetic Floors", text: CARPET, quantity: 72, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "vinyl", section: "Synthetic Floors", text: VINYL, quantity: 10, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish" },
  { id: "fee", section: "Site services", text: "Project management", quantity: 1, unit: "nos" },
], { project: { booth_width: 8, booth_depth: 9, staff_booth_size: { booth_width: null, booth_depth: null, booth_area_sqm: 96, stated: "clear" } } });

try {
  await run.start(draft, { storage: "sqlite" });
  await run.seedDatabase();
  const page = await run.signedInPage(), flow = new QuoteFlow(run, page);
  const output = async () => Object.fromEntries((await flow.output()).rows.map(([, words, size, price, amount]) => [words, [size, price, amount]]));
  const type = (id, field, value) => staff.typeInOutput(page, id, field, value, { saved: false });
  const priceCell = async (id) => page.locator(`#pricingMatchesBody tr[data-output-row="${await staff.outputIndex(page, id)}"] [data-output-edit-field="unit_price_override"]`).click();
  const resetBasis = async () => {
    await run.openPanel(page, "basis");
    await page.locator("#resetQuoteBasisButton").click();
    await page.locator("#confirmResetDraftButton").click();
    await staff.idle(page);
  };
  const priceFindings = () => page.locator("#basisReviewSurface .analysis-findings-card li").filter({ hasText: /price/i }).allInnerTexts();
  const basisHas = (id) => page.locator(`#basisReviewSurface li[data-basis-key="${id}"]`).count();

  await run.buildToBasis(page, { knownDetails: "Booth is 96 sqm" });
  same([await basisHas("fee"), await basisHas(FEE)], [0, 1], "a standard row in its own words is listed beside the analysis' line for it");
  await staff.toOutput(page);
  for (const [id, field, value] of [["carpet", "unit_price_override", "12"], ["vinyl", "unit_price_override", "11"],
    [FEE, "description", OFFICE], [FEE, "unit_price_override", "900"]]) await type(id, field, value);
  await staff.idle(page);
  await flow.analyseAgain(draft);
  same([await basisHas("fee"), await basisHas(FEE)], [1, 1], "the analysis' line for a service is gone beside a standard row in other words");

  // The list price for the vinyl, and then its row deleted.
  await staff.toOutput(page);
  same((await output())["Project management"]?.[2], "Price to be discussed", "the analysis' own line for the service does not wait for its price");
  await type("fee", "unit_price_override", "300");
  await priceCell("vinyl");
  await page.locator("#pricingMatchesBody [data-output-reference-action]").first().click();
  await page.waitForFunction(() => !state.outputReferenceSelection && state.outputRows.find((row) => row.source_basis_line_id === "vinyl").pricing_authority?.variant === "catalog", null, { timeout: 30000 });
  await staff.idle(page);
  await page.locator(`#pricingMatchesBody tr[data-output-row="${await staff.outputIndex(page, "vinyl")}"] [data-output-delete-row]`).click();
  await page.locator("#confirmOutputDeleteButton").click();
  await staff.idle(page);

  await run.openPanel(page, "basis");
  await page.locator('#basisReviewSurface [data-known-details-size="apply"]').click();
  await page.locator("#basisReviewSurface [data-known-details-size-proposal]").waitFor({ state: "detached" });
  await staff.idle(page);
  const id = await flow.quoteId();
  await flow.toDashboard();
  await run.openDashboardQuote(page, id);
  await resetBasis();
  same(await priceFindings(), [], "Analysis Findings name a price that is as staff left it");
  same([await basisHas("fee"), await basisHas(FEE)], [1, 1], "Reset Draft lost or doubled a service");
  await staff.toOutput(page);
  await type("fee", "unit_price_override", "300");
  await staff.idle(page);
  const rows = await output();
  same([CARPET, VINYL, "Project management", OFFICE].map((words) => rows[words]),
    [["96 sqm", "12.00", "1,152.00"], ["10 sqm", "10.40", "104.00"], ["1 nos", "300.00", "300.00"], ["1 nos", "900.00", "900.00"]], "Output does not hold the prices staff decided");
  await flow.checkExcelIsOutput(await flow.excel());
  run.finish({ rows });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
