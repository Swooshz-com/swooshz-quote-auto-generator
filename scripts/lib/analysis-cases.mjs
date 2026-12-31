// Shared by the browser checks of a running analysis (#209): the booth's one synthetic line, the answers that are not the
// app's own, what staff see of the analysis, and one case at a time with its job starts and AI calls counted.
// Synthetic data and the mock AI only, no paid AI.
import fs from "node:fs/promises";
import path from "node:path";

export const line = { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm",
  keyword: "synthetic-floors-synthetic-carpet-tile" };
export const reply = (changes = {}) => ({ raw: {
  analysis_findings: [], blocking_clarification_questions: [],
  project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "synthetic-floors", title: line.section, lines: [
    { id: line.id, tag: "Include", text: line.text, quantity: line.quantity, unit: line.unit, confidence_pct: 95, pricing_keyword: line.keyword }] }],
  line_items: [{ source_basis_line_id: line.id, section: line.section, description: line.text, quantity: line.quantity, unit: line.unit,
    pricing_keyword: line.keyword }],
  ...changes,
} });
export const questions = [{ id: "counter", question: "Counter size: how wide is the synthetic counter?", reason: "Synthetic", answer_type: "text", choices: [] }];

const PROXY_PAGE = "<!doctype html><title>Synthetic proxy</title><h1>The service is not answering</h1>";
export const proxyPage = (status) => (route) => route.fulfill({ status, contentType: "text/html", body: PROXY_PAGE });
export const json = (status, body) => (route) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
export const JOB_STATUS = "**/api/jobs/job-*";

export const outcome = (page) => page.evaluate(() => ({
  stage: state.workflowStage, running: state.isAnalysisRunning, job: state.activeJob?.id || "", aiFailed: state.aiFailed,
  lines: state.quoteBasisSections.flatMap((section) => section.lines || []).map((row) => row.id), items: state.lineItems.length,
  findings: state.analysisFindings.map((finding) => finding.text), questions: state.blockingClarificationQuestions.map((entry) => entry.question),
  mode: state.lastAnalysisMode, run: currentGenerationContext().run_id,
  popup: document.querySelector("#stepMessagePopup")?.hidden === false ? document.querySelector("#stepMessagePopup").innerText.trim() : "",
  banner: elements.aiFailureBanner.hidden ? "" : elements.aiFailureBanner.innerText.trim(),
  surface: elements.basisReviewSurface.innerText.trim().slice(0, 200), confirmOpen: !elements.analysisConfirmModal.hidden,
  filesChanged: referenceFilesChangedSinceAnalysis(),
}));
export const settled = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy()
  && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
export const basisArrived = (seen) => seen.lines.includes(line.id) && seen.items > 0 && !seen.job && !seen.popup;

// The Quote Basis card as staff see it: its rows, the analysed line on screen, and whether its step tab opens.
export const card = (page) => page.evaluate((id) => {
  const row = document.querySelector(`#basisReviewSurface li[data-basis-key="${id}"]`);
  const tab = document.querySelector('button[data-side-panel="basis"]');
  return { rows: [...document.querySelectorAll("#basisReviewSurface li[data-basis-key]")].map((item) => item.innerText.replace(/\s+/g, " ").trim()).join(" | "), line: Boolean(row && row.getClientRects().length),
    questions: document.querySelectorAll("#basisReviewSurface [data-clarification-index]").length,
    tabOpen: !tab.disabled && tab.getAttribute("aria-disabled") !== "true" };
}, line.id);
export const sameCard = (before, after) => before.line && after.line && after.tabOpen && after.rows === before.rows;
export const said = (page) => page.waitForFunction(() => document.querySelector("#stepMessagePopup")?.hidden === false
  || !elements.aiFailureBanner.hidden, null, { timeout: 60000 });
// The finished job as the server's own starter draft answers when the AI fails, which the mock AI never gives.
export const aiFailedJob = (reference) => (job) => ({ ...job, result: { ...job.result, source: "local", ai_failed: true, error_reference: reference } });

export class AnalysisCases {
  constructor(run, only = "") {
    this.run = run;
    this.only = only;
    this.result = { checks: {} };
    this.failed = [];
  }

  check(name, ok, detail) {
    this.result.checks[name] = Boolean(ok);
    if (!ok) this.failed.push({ name, detail });
  }

  async aiCalls() {
    const counted = await fs.readFile(path.join(this.run.runRoot, "mock-provider-count.json"), "utf8").catch(() => "{}");
    return JSON.parse(counted).mock_invocations || 0;
  }

  // One case in a browser of its own, a client of its own for the per-minute limits. A failure (a wait that times out on
  // the old build) is recorded and the next case still runs. expectedCalls is the AI calls, when not one for each start.
  async testCase(name, body, { expectedStarts = 1, expectedCalls = expectedStarts } = {}) {
    if (!name.includes(this.only)) return;
    const page = await this.run.signedInPage({ address: `198.51.100.${1 + Object.keys(this.result.checks).length % 250}` });
    const starts = [];
    const sent = [];
    page.on("request", (request) => {
      if (request.method() !== "POST" || new URL(request.url()).pathname !== "/api/jobs") return;
      starts.push(request.postDataJSON()?.job_id);
      sent.push(request.postData() || "");
    });
    const callsBefore = await this.aiCalls();
    try {
      const { ok, detail } = await body(page, starts, sent);
      const calls = await this.aiCalls() - callsBefore;
      this.check(name, ok && starts.length === expectedStarts && calls === expectedCalls, { ...detail, starts, calls });
    } catch (error) {
      this.check(name, false, { error: String(error?.message || error).slice(0, 500), starts, page: await outcome(page).catch(() => null) });
    } finally {
      if (!page.isClosed()) await page.unrouteAll({ behavior: "ignoreErrors" });
      await page.context().close();
    }
  }

  // A new quote up to its running first analysis, with these reference files beside its render.
  async start(page, { highQuality = false, references = [] } = {}) {
    await this.run.buildToBasis(page, { startAnalysis: false, references });
    await page.locator(highQuality ? "#analysisConfirmHighQualityButton" : "#analysisConfirmStartButton").click();
    await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 15000 });
  }

  // Re-Analyse on the quote in the page, up to its running analysis.
  async reAnalyse(page) {
    await page.locator("#analyseAgainButton").click();
    await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 15000 });
  }

  // What the page is told of a job while held: the real job, still running. A refusal passes through as it is.
  async holdStatus(page, finish = (job) => job) {
    const held = { open: false };
    const handler = async (route) => {
      const response = await route.fetch();
      if (!response.ok()) return route.fulfill({ response });
      const job = await response.json();
      const done = !["queued", "running"].includes(job.status);
      if (held.open && done) return route.fulfill({ json: finish(job) });
      const { result: _result, ...running } = job;
      return route.fulfill({ json: { ...running, status: "running" } });
    };
    await page.route(JOB_STATUS, handler);
    return () => { held.open = true; };
  }

  // The sign-in ends and staff refresh the page: the server's own "Sign in required" page. The page's own job read gets no
  // answer from here on: its refusal takes the page to /login, and that cancels a refresh which is answered late.
  async refreshSignedOut(page) {
    const unanswered = () => {};
    await page.route(JOB_STATUS, unanswered);
    await page.context().clearCookies();
    await page.reload();
    await page.getByText("Sign in required").waitFor({ timeout: 30000 });
    await page.unroute(JOB_STATUS, unanswered);
  }

  // The status answers stay bad until the page stops asking: the analysis is kept, unread.
  async toLimit(page) {
    await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    const limit = await outcome(page);
    await page.unroute(JOB_STATUS);
    return limit;
  }

  async answerQuestions(page, answer) {
    await page.locator("#basisReviewSurface [data-clarification-index]").first().fill(answer);
    await page.locator("#basisReviewSurface button[type=submit]").click();
  }

  // A quote with its lines ticked, and its card.
  async quoteReady(page) {
    await this.run.buildToBasis(page);
    await this.run.tickOpenLines(page);
    await settled(page);
    return card(page);
  }

  // A quote confirmed with every step filled in, open at this step.
  async finishedQuote(page, panel = "customer") {
    await this.quoteReady(page);
    await this.run.confirm(page);
    await settled(page);
    if (panel !== "output") await this.run.openPanel(page, panel);
    await settled(page);
  }

  // An analysis that only asks how wide the counter is: the quote's first, or the one `begin` starts.
  async askQuestions(page, begin = () => this.start(page)) {
    await page.route(JOB_STATUS, async (route) => {
      const job = await (await route.fetch()).json();
      if (job.result) job.result = { ...job.result, blocking_clarification_questions: questions, quote_basis_sections: [], line_items: [] };
      return route.fulfill({ json: job });
    });
    await begin();
    await page.waitForFunction(() => state.blockingClarificationQuestions.length && !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    await page.unroute(JOB_STATUS);
  }

  async answeredToLimit(page, answer) {
    await this.askQuestions(page);
    await page.route(JOB_STATUS, proxyPage(502));
    await this.answerQuestions(page, answer);
    await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 15000 });
    return this.toLimit(page);
  }
}
