// A Quote Basis chat (Re) proposal and the tab's browser copy (#209). While the proposal is open, a newer save on another
// computer is never loaded over it: a refresh keeps it and says "Quote not saved". Once discarded, the tab holds nothing
// the server lacks, so a refresh loads that newer copy with no dialog, whether the tab was refreshed before Discard or
// the chat was left open. Synthetic data and the mock AI only, no paid AI. Every check runs and is reported.
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("chat-proposal-copy");
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const lines = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos" },
].map((line) => ({ ...line, keyword: slug(line.section) + "-" + slug(line.text.replace(/^(?:sqm|nos\.) /, "")) }));
const scenario = { basis_chat_tag: "Exclude", raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: lines.map(({ id, section, text, quantity, unit, keyword }) => ({ id: slug(section), title: section,
    lines: [{ id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword }] })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };

const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};
const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise,
  null, { timeout: 60000 });
const refresh = async (page) => {
  await idle(page);
  await page.reload();
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
  // The dialog, when there is one, opens at the end of the page's start.
  await page.waitForFunction(() => document.querySelector("#excelGeneratingModal")?.classList.contains("is-open"), null, { timeout: 1500 }).catch(() => {});
};
const view = (page) => page.evaluate(() => ({
  quote: state.quoteSessionId || "", version: state.pricingDraftVersion, proposal: Boolean(state.basisChat?.proposal),
  dialog: document.querySelector("#excelGeneratingModal")?.classList.contains("is-open") ? document.querySelector("#excelGeneratingTitle").innerText.trim() : "",
  spotlight: normalizeBasisTag(state.quoteBasisSections.flatMap((section) => section.lines || []).find((line) => line.id === "spotlight")?.tag),
}));
const propose = async (page) => {
  await run.openPanel(page, "basis");
  const [section, index] = await page.evaluate(() => {
    const owner = state.quoteBasisSections.find((item) => (item.lines || []).some((line) => line.id === "carpet"));
    return [owner.id, owner.lines.findIndex((line) => line.id === "carpet")];
  });
  await page.locator(`#basisReviewSurface [data-revise-section="${section}"][data-revise-line-index="${index}"]`).click();
  await page.locator("#basisChatPrompt").fill("Remove this line");
  await page.locator("#basisChatSendButton").click();
  await page.locator("#basisChatApplyButton:not([disabled])").waitFor({ timeout: 30000 });
};
const discard = (page) => page.locator("#basisChatKeepButton:not([disabled])").click({ timeout: 15000 });

let otherComputer = null;
// The other computer opens the quote, changes a line and saves it.
const newerSave = async (quote) => {
  const page = otherComputer;
  if (await page.evaluate(() => state.activeAppView) !== "dashboard") {
    await idle(page);
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  }
  await page.evaluate(() => loadQuoteDashboard());
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
  await run.openDashboardQuote(page, quote);
  await run.openPanel(page, "basis");
  await run.tag(page, "spotlight", "Exclude");
  await run.openPanel(page, "quote_company");
  await idle(page);
  return page.evaluate(() => state.pricingDraftVersion);
};
// One tab with its own saved quote: act on a proposal, let the other computer save, then refresh the tab.
const scenarioStep = async (name, act, holds) => {
  const page = await run.signedInPage();
  try {
    await run.buildToBasis(page);
    await run.tickOpenLines(page);
    await run.openPanel(page, "quote_company");
    await idle(page);
    await propose(page);
    await act(page);
    await idle(page);
    const before = await view(page);
    const newer = await newerSave(before.quote);
    await refresh(page);
    const after = await view(page);
    result[name] = { before, newer, after };
    check(name, newer && newer !== before.version && holds(after, newer), result[name]);
  } catch (error) {
    check(name, false, String(error?.message || error).slice(0, 600));
  } finally {
    await page.context().close();
  }
};
const loadsNewerCopy = (after, newer) => after.dialog === "" && after.version === newer && !after.proposal && after.spotlight === "Exclude";

try {
  await run.start(scenario);
  otherComputer = await run.signedInPage();
  await scenarioStep("openProposalIsHeld", async () => {}, (after) => after.dialog === "Quote not saved" && after.version === false && after.proposal);
  await scenarioStep("discardAfterRefreshLoadsNewerCopy", async (page) => {
    await refresh(page);
    await discard(page);
    await page.locator("#basisChatCloseButton").click();
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden" });
  }, loadsNewerCopy);
  await scenarioStep("discardWithChatOpenLoadsNewerCopy", discard, loadsNewerCopy);

  result.failed = failed;
  if (failed.length) throw new Error("chat proposal copy checks failed: " + JSON.stringify(failed));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
