// A long quote, as staff see it (#445): every row and price is kept through Confirm, lines X'd and ticked back in, one or all of
// them at once, a reopen and Duplicate, and staff read no refusal. The Excel and PDF of a longer one: tests/test_long_quotes.py.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";

const run = new SyntheticQuoteRun("long-quote");
const staff = new OutputStaff(run);
const { idle, toOutput } = staff;
const seconds = {};
const timed = async (name, step) => {
  const start = Date.now();
  await step();
  seconds[name] = Math.round((Date.now() - start) / 100) / 10;
};

// Over every count a request or a saved quote used to be held to: 100 new matches, 200 rows and 400 prices.
const LINES = Array.from({ length: 450 }, (_, index) => ({ id: "many-" + index, text: "Synthetic carpet tile flooring across the full booth footprint, part " + (index + 1),
  quantity: index + 1, unit: "sqm", pricing_keyword: "synthetic-floors-synthetic-carpet-tile" }));
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "section-0", title: "Synthetic Floors", lines: LINES.map((line) => ({ ...line, tag: "Include", confidence_pct: 95 })) }],
  line_items: LINES.map(({ id, text, ...line }) => ({ ...line, source_basis_line_id: id, section: "Synthetic Floors", description: text })),
} };
const LATE = LINES.at(-1).id;

const whole = async (page, where, without = []) => {
  const { output } = await staff.quoteOnScreen(page);
  const wrong = LINES.filter(({ id, quantity }) => (without.includes(id) ? output[id]
    : output[id]?.[1] !== "catalog" || output[id][2] !== 14.4 || output[id][3] !== quantity)).map(({ id }) => id);
  assert(!wrong.length, where + " has lost rows or prices", { rows: Object.keys(output).length, wrong: wrong.length, first: wrong[0] });
};
const tickAll = async (page, action) => {
  await page.locator(`#basisReviewSurface [data-basis-section="section-0"][data-basis-section-action="${action}"]`).first().click();
  await idle(page);
};

async function kept() {
  await run.start(scenario);
  const page = await run.signedInPage();
  const refused = [];
  page.on("response", (response) => { if (response.status() >= 400 && response.url().includes("/api/")) refused.push(response.status() + " " + response.url()); });
  await timed("quote basis", () => run.buildToBasis(page));
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  await timed("tick all", () => tickAll(page, "Include"));
  await timed("confirm", () => toOutput(page));
  await whole(page, "Output after Confirm");

  // One late line X'd, confirmed out and ticked back in.
  await run.openPanel(page, "basis");
  await timed("x one", async () => { await run.tag(page, LATE, "Exclude"); await toOutput(page); });
  await whole(page, "Output without one line", [LATE]);
  await run.openPanel(page, "basis");
  await timed("tick one", async () => { await run.tag(page, LATE, "Include"); await toOutput(page); });
  await whole(page, "Output with the line ticked back in");

  // Then all of them at once: Confirm asks for all their prices again.
  await run.openPanel(page, "basis");
  await timed("x all", async () => { await tickAll(page, "Exclude"); await toOutput(page); });
  await whole(page, "Output without the lines", LINES.map(({ id }) => id));
  await run.openPanel(page, "basis");
  await timed("tick all back", async () => { await tickAll(page, "Include"); await toOutput(page); });
  await whole(page, "Output with every line ticked back in");

  await timed("dashboard", () => staff.toDashboard(page));
  await timed("reopen", () => run.openDashboardQuote(page, sourceId));
  await whole(page, "the reopened quote");
  let copyId;
  await timed("duplicate", async () => { copyId = await staff.duplicate(page, sourceId); });
  await run.openDashboardQuote(page, copyId);
  await whole(page, "the copy");
  assert(!refused.length, "staff's work was refused", refused);
  return { rows: await page.evaluate(() => state.outputRows.length), seconds };
}

try {
  run.finish(await kept());
} catch (error) {
  console.error(JSON.stringify(seconds));
  run.fail(error);
} finally {
  await run.close();
}
