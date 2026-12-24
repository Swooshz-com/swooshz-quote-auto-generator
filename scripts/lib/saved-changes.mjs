// One change on a saved quote, then nothing else: staff wait, close the tab, open a new one and press Modify. Each case
// says whether the change is still there. Used by scripts/playwright-saved-changes.mjs. Synthetic data, no paid AI.
import { assert } from "./synthetic-quote-run.mjs";
import fs from "node:fs/promises";
import path from "node:path";

export class SavedChanges {
  static SAVE_ROUTES = ["/api/quote-sessions", "/api/quote-sessions/line-decisions"];

  // holdMs: how long staff look at the screen before they close the tab.
  constructor(run, { holdMs = 3000 } = {}) {
    this.run = run;
    this.holdMs = holdMs;
    this.cases = [];
    this.saves = [];
    this.watched = new WeakSet();
  }

  // Every quote save this browser sends, with the server's answer.
  watch(page) {
    const context = page.context();
    if (this.watched.has(context)) return;
    this.watched.add(context);
    context.on("response", (response) => {
      const route = new URL(response.url()).pathname;
      if (response.request().method() === "POST" && SavedChanges.SAVE_ROUTES.includes(route)) {
        this.saves.push({ at: Date.now(), route, status: response.status(), body: response.request().postDataJSON() });
      }
    });
  }

  idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });

  async toDashboard(page) {
    if (await page.evaluate(() => state.activeAppView) !== "dashboard") await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  }

  // The tab closes as staff close it, then a new tab in the same browser opens the quote with Modify.
  async inNewTab(page, quoteId, panel) {
    const context = page.context();
    const closed = page.waitForEvent("close", { timeout: 15000 }).catch(() => {});
    page.on("dialog", (dialog) => dialog.accept().catch(() => {}));
    await page.close({ runBeforeUnload: true });
    await closed;
    const next = await context.newPage();
    next.on("pageerror", (error) => this.run.pageErrors.push(error.message));
    await next.goto(this.run.server.baseUrl + "/");
    await next.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
    await this.toDashboard(next);
    await this.modify(next, quoteId, panel);
    return next;
  }

  async modify(page, quoteId, panel) {
    await this.run.openDashboardQuote(page, quoteId);
    // Its files and logo load after it shows.
    await page.waitForFunction(() => !appIsBusy() && !draftFileContents.holdsBackList(), null, { timeout: 30000 });
    if (await page.evaluate(() => state.activeSidePanel) !== panel) await this.run.openPanel(page, panel);
    await this.idle(page);
  }

  // change(page) is the one thing staff do; read(page) is what they see of it, before, after and in the new tab.
  async keeps(page, name, { quoteId, panel, change, read, holdMs = this.holdMs }) {
    this.watch(page);
    const seen = { name };
    this.cases.push(seen);
    if (await page.evaluate(() => state.activeSidePanel) !== panel) await this.run.openPanel(page, panel);
    await this.idle(page);
    const before = JSON.stringify(await read(page));
    const savesBefore = this.saves.length;
    await change(page);
    const done = Date.now();
    const typed = JSON.stringify(await read(page));
    assert(typed !== before, name + ": the change did not take on the page", before.slice(0, 400));
    await page.waitForTimeout(holdMs);
    const dialog = await SavedChanges.dialog(page);
    const saves = this.saves.slice(savesBefore);
    const next = await this.inNewTab(page, quoteId, panel);
    const after = JSON.stringify(await read(next));
    seen.verdict = after === typed ? "KEPT" : after === before ? "LOST" : "CHANGED";
    seen.savedAfterMs = saves.map((save) => save.at - done);
    seen.routes = saves.map((save) => save.route.split("/").at(-1) + " " + save.status);
    if (dialog) seen.dialog = dialog;
    if (seen.verdict !== "KEPT") Object.assign(seen, { before: before.slice(0, 300), typed: typed.slice(0, 300), after: after.slice(0, 300) });
    return next;
  }

  static dialog = (page) => page.evaluate(() => (elements.excelGeneratingModal.hidden ? ""
    : elements.excelGeneratingTitle.textContent.trim() + ": " + elements.excelGeneratingMessage.textContent.trim()));

  // Fails with every change that did not come back, so one run names them all.
  check() {
    const wrong = this.cases.filter((seen) => seen.verdict !== "KEPT" || seen.dialog);
    assert(!wrong.length, `${wrong.length} of ${this.cases.length} changes were not in the quote after the tab closed`, wrong);
    return this.cases.map(({ name, savedAfterMs, routes }) => ({ name, savedAfterMs, routes }));
  }

  // Re on one line: the reply the AI gives, the message, then Apply.
  async revise(page, lineId, message, reply) {
    await fs.writeFile(path.join(this.run.runRoot, "basis-chat-reply.json"), JSON.stringify({ tag: null, quantity: null, unit: null, ...reply }));
    await page.locator(`#basisReviewSurface li[data-basis-key="${lineId}"] .basis-line-tool`).click();
    await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#basisChatPrompt").fill(message);
    await page.locator("#basisChatSendButton").click();
    await page.locator("#basisChatApplyButton:not([disabled])").waitFor({ state: "visible", timeout: 30000 });
    await page.locator("#basisChatApplyButton").click();
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
  }

  async typeSize(page, lineId, value) {
    await (await this.run.basisControl(page, lineId, "[data-basis-quantity-edit]")).click();
    const box = page.locator("#basisReviewSurface .basis-quantity-input").first();
    await box.fill(value);
    await box.press("Enter");
  }

  async resetDraft(page, buttonId) {
    await page.locator("#" + buttonId).click();
    await page.locator("#confirmResetDraftButton").click();
    await page.locator("#resetDraftConfirmModal").waitFor({ state: "hidden", timeout: 5000 });
  }

  // What staff see of some lines: decision, size, words, item, and whether the price waits for later.
  static lines = (...ids) => (page) => page.evaluate((wanted) => state.quoteBasisSections.flatMap((section) => (section.lines || [])
    .filter((line) => !wanted.length || wanted.includes(line.id)).map((line) => {
      const row = basisPricingRow(line, section);
      return [line.id, normalizeBasisTag(line.tag), String(line.quantity ?? ""), line.unit || "", line.text, line.pricing_keyword || "",
        Boolean(line.custom_confirmed), Boolean(row?.deferred_pricing), Boolean(row?.reincluded_catalog_selection)];
    })), ids);

  static output = (page) => page.evaluate(() => state.outputRows.map((row) => [row.source_basis_line_id, row.section, row.description, String(row.quantity), row.unit,
    row.price_mode, effectiveOutputUnitPrice(row)]).sort());
}
