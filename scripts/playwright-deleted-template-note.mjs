// An admin tags a pricing reference to a quote template, then deletes that template. The next Excel of a quote priced from
// it is laid out by the workspace default, and staff read why, where a quote's other notes show; also when the page is
// refreshed while the file is made (#443 row 19). Database storage, as live. Synthetic data, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const NOTE = "The template tagged to this pricing reference was deleted, so the default template was used.";
const TEMPLATES = "/api/settings/quote-templates";
const run = new SyntheticQuoteRun("deleted-template-note");
const result = {};

// What the message popup says, and whether staff can see it: nothing stands over it.
const said = (page) => page.evaluate(() => {
  const popup = document.querySelector("#stepMessagePopup");
  if (popup.hidden) return "";
  const box = popup.getBoundingClientRect();
  const inFront = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
  return popup.contains(inFront) ? document.querySelector("#stepMessagePopupMessages").innerText.trim() : "covered";
});

try {
  await run.start(cannedDraft([{ id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" }],
    { profile: "6m x 6m booth footprint, corner" }), { storage: "sqlite" });
  await run.seedDatabase();
  const page = await run.signedInPage();
  const flow = new QuoteFlow(run, page);
  const definition = JSON.parse(await fs.readFile(new URL("../templates/quote-template/standard.json", import.meta.url), "utf8"));
  const saved = await run.api(page, "POST", TEMPLATES, { definition: { ...definition, name: "Synthetic Tagged Template" } });
  const template = saved.body.template;
  const tagged = await run.api(page, "POST", "/api/settings/pricing-references/synthetic-reference/quote-template", { source: "company", quote_template_id: template?.id });
  same([saved.status, tagged.status], [200, 200], "the pricing reference was not tagged to the template");
  await run.buildToBasis(page);
  await run.tickOpenLines(page);
  await flow.confirmPricing();

  await flow.excel();
  assert(await said(page) === "", "an Excel laid out by the tagged template says something", await said(page));

  const removed = await run.api(page, "DELETE", `${TEMPLATES}/${template.id}?save_number=${template.save_number}`);
  assert(removed.status === 200, "the template was not deleted", removed);
  await flow.excel();
  assert(await page.locator("#excelGeneratingModal").isHidden(), "the Excel window is still open");
  result.afterExcel = await said(page);
  assert(result.afterExcel === NOTE, "staff are not told that the default template was used", result.afterExcel);
  await page.screenshot({ path: path.join(run.runRoot, "deleted-template-note.png") });

  // A refresh while the next Excel is made: the page finds its run again, and says it with the file. A price is typed
  // first, as an unchanged quote gets the file it has.
  await page.locator("#stepMessagePopupClose").click();
  await flow.typePrice(await page.evaluate(() => state.outputRows[0].description), "12");
  let hold = true;
  await page.route("**/api/jobs/*", (route) => (hold && route.request().method() === "GET" ? new Promise(() => {}) : route.fallback()));
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => state.activeJob?.phase === "running", null, { timeout: 20000 });
  hold = false;
  await page.reload();
  await page.locator("#excelGeneratingModal.is-ready").waitFor({ state: "visible", timeout: 30000 });
  result.afterRefresh = [await page.locator("#excelGeneratingTitle").innerText(), await said(page)];
  same(result.afterRefresh, ["Excel ready", NOTE], "staff are not told after a refresh that the default template was used");
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
