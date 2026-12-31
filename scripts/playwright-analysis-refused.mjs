// What an analysis leaves when it does not go well (#209). One the server refuses, one that fails and one that cannot
// start keep the quote on its card, with Confirm working, without a refresh. Two quotes whose first analysis failed in
// one tab never show each other's reference (#250). Every case counts the job starts and AI calls.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { AnalysisCases, JOB_STATUS, aiFailedJob, card, json, outcome, reply, said, sameCard, settled } from "./lib/analysis-cases.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";
import { analysisFailure } from "./rehearsal-check.mjs";

const run = new SyntheticQuoteRun("analysis-refused");
const cases = new AnalysisCases(run, process.argv[2] || "");
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const quoteReady = cases.quoteReady.bind(cases);
const START = "**/api/jobs";
const MOST_SAVES_PER_BROWSER = 24;
const confirmOpensCustomer = async (page) => {
  await page.locator("#sideNextButton").click();
  await page.waitForFunction(() => !appIsBusy() && (state.basisConfirmed || document.querySelector("#stepMessagePopup")?.hidden === false), null, { timeout: 30000 });
  return page.evaluate(() => state.basisConfirmed && state.activeSidePanel === "customer" && state.outputRows.length > 0);
};

async function refusedReAnalyse() {
  // The server's own refusals: an analysis with nothing to quote, and one whose AI call fails.
  // named: what the rehearsal check calls that same answer (null: an answer the AI did give).
  const refusals = {
    nothingToQuote: { scenario: reply({ quote_basis_sections: [], line_items: [] }), pattern: /Code: DESIGN_REQUIRED\.$/, named: "nothing_to_quote" },
    aiError: { scenario: {}, pattern: /^AI analysis failed\. .+ Reference: ERR-[0-9A-F]{8}\. Code: ANALYSIS_FAILED\.$/, expectedCalls: 1,
      refreshes: [false, true], named: "not_usable" },
    starterDraft: { finish: aiFailedJob("ERR-0000ABCD"), pattern: /Reference: ERR-0000ABCD\. Code: ANALYSIS_FAILED\.$/, named: "not_usable" },
    changedReference: { finish: (job) => ({ ...job, result: { ...job.result, pricing_reference_basis: { ...job.result.pricing_reference_basis, digest_sha256: "0".repeat(64) } } }),
      pattern: /Code: PRICING_REFERENCE_UNAVAILABLE\.$/, confirm: false, named: null },
  };
  for (const [name, { scenario, finish = (job) => job, pattern, named, confirm = true, expectedCalls = 2, refreshes = [false] }] of Object.entries(refusals)) {
    for (const refresh of refreshes) {
      await testCase(`refusedReAnalyseKeepsTheCard:${name}:${refresh ? "afterRefresh" : "noRefresh"}`, async (page) => {
        const before = await quoteReady(page);
        let answer = null;
        if (scenario) await run.setScenario(scenario);
        try {
          const release = await cases.holdStatus(page, (job) => (answer = finish(job)));
          await cases.reAnalyse(page);
          await page.waitForFunction(() => state.activeJob?.phase === "running", null, { timeout: 30000 });
          if (refresh) {
            await page.reload();
            await page.waitForFunction(() => typeof state !== "undefined" && state.isAnalysisRunning, null, { timeout: 30000 });
          }
          release();
          await said(page);
          await settled(page);
        } finally {
          await run.setScenario(reply());
        }
        const seen = await outcome(page);
        const after = await card(page);
        // Confirm works on the lines the quote kept: a Re-Analyse that failed is not the quote's own failure.
        const confirmed = confirm ? await confirmOpensCustomer(page) : null;
        const answered = analysisFailure(answer)?.stepFacts ?? null;
        const sameName = named === null ? answered === null : answered?.ai_answer === named && (seen.popup || seen.banner).includes(answered.error_reference);
        return { ok: sameCard(before, after) && seen.stage === "basis_review" && !seen.aiFailed && !seen.job && pattern.test(seen.popup || seen.banner)
          && confirmed !== false && sameName, detail: { before, after, seen, confirmed, answered } };
      }, { expectedStarts: 2, expectedCalls });
    }
  }
}

async function reAnalyseThatCannotStart() {
  const REFUSED = { status: "blocked", errors: ["Too many requests. Please wait and try again."], error_code: "RATE_LIMITED" };
  const answers = {
    startRefused: [START, json(429, REFUSED), 2],
    startWithoutARun: [START, async (route) => {
      const { generation_run_id: _run, ...body } = await (await route.fetch()).json();
      return route.fulfill({ json: body });
    }, 2],
    saveRefused: ["**/api/quote-sessions", json(500, { status: "failed", errors: ["Synthetic save failure"], error_reference: "ERR-0000ABCD" }), 1],
  };
  for (const [name, [route, answer, expectedStarts]] of Object.entries(answers)) {
    await testCase(`reAnalyseCannotStartKeepsTheCard:${name}`, async (page) => {
      const before = await quoteReady(page);
      await page.route(route, (request) => (request.request().method() === "POST" ? answer(request) : request.fallback()));
      await cases.reAnalyse(page).catch(() => {});
      await said(page);
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
      const seen = await outcome(page);
      const after = await card(page);
      await page.waitForTimeout(name === "startWithoutARun" ? 1500 : 0);
      return { ok: sameCard(before, after) && seen.stage === "basis_review" && !seen.job && Boolean(seen.popup || seen.banner), detail: { before, after, seen } };
    }, { expectedStarts, expectedCalls: name === "startWithoutARun" ? 2 : 1 });
  }
  // The page is refreshed before its start reached the server: it starts that same job again, and the server refuses.
  await testCase("reAnalyseCannotStartKeepsTheCard:refusedAfterRefresh", async (page, starts) => {
    const before = await quoteReady(page);
    let held = true;
    let sent = null;
    const reached = new Promise((resolve) => { sent = resolve; });
    await page.route(START, (route) => (held ? sent() : json(429, REFUSED)(route)));
    await cases.reAnalyse(page);
    await reached;
    held = false;
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
    await said(page);
    await settled(page);
    const seen = await outcome(page);
    const after = await card(page);
    return { ok: sameCard(before, after) && seen.stage === "basis_review" && !seen.job && starts[1] === starts[2], detail: { before, after, seen, starts: [...starts] } };
  }, { expectedStarts: 3, expectedCalls: 1 });
  // In the questions step the questions come back, with their answers, and the step stays open.
  await testCase("refusedAnswersKeepTheQuestions", async (page) => {
    await cases.askQuestions(page);
    await run.setScenario(reply({ quote_basis_sections: [], line_items: [] }));
    try {
      await cases.answerQuestions(page, "1 metre");
      await said(page);
      await settled(page);
    } finally {
      await run.setScenario(reply());
    }
    const after = await card(page);
    const answer = await page.locator("#basisReviewSurface [data-clarification-index]").first().inputValue().catch(() => null);
    return { ok: after.questions === 1 && after.tabOpen && answer === "1 metre", detail: { after, answer, seen: await outcome(page) } };
  }, { expectedStarts: 2 });
}

// Two quotes each fail their first analysis in one tab, with references of their own. Reopened, each says its own failure
// as it opens, in Next's tooltip and on Confirm, and never the other's reference, which would send support to the wrong
// record (#250, PR 616 G2 L1).
async function twoFailedQuotesInOneTab() {
  await testCase("twoFailedQuotesNeverShowEachOthersReference", async (page) => {
    const FAILED = /^AI analysis failed\. .+ Code: ANALYSIS_FAILED\.$/;
    const popup = () => page.evaluate(() => (document.querySelector("#stepMessagePopup").hidden ? "" : document.querySelector("#stepMessagePopup").innerText.trim()));
    const shown = async () => {
      const opened = await popup();
      const tooltip = await page.locator("#sideNextButton").getAttribute("title");
      if (opened) await page.locator("#stepMessagePopupClose").click();
      await page.locator("#sideNextButton").click({ force: true });
      await page.waitForFunction(() => document.querySelector("#stepMessagePopup").hidden === false && !appIsBusy(), null, { timeout: 15000 }).catch(() => {});
      const pressed = await popup();
      if (pressed) await page.locator("#stepMessagePopupClose").click();
      return { opened, tooltip, pressed };
    };
    const toDashboard = async () => {
      await page.locator("#backToDashboardButton").click();
      await page.waitForFunction(() => state.activeAppView === "dashboard" && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
    };
    const quotes = [];
    const seen = {};
    for (const reference of ["ERR-0000ABCD", "ERR-0000C0B1"]) {
      const release = await cases.holdStatus(page, aiFailedJob(reference));
      release();
      await cases.start(page);
      await page.waitForFunction(() => state.aiFailed && !appIsBusy(), null, { timeout: 60000 });
      await settled(page);
      await page.unroute(JOB_STATUS);
      quotes.push(await page.evaluate(() => state.quoteSessionId));
      seen[reference] = await shown();
      await toDashboard();
    }
    const own = Object.entries(seen).every(([reference, words]) => Object.values(words).every((text) => FAILED.test(text) && text.includes(`Reference: ${reference}.`)));
    // Each is opened right after the other one was on screen.
    const reopened = [];
    for (const id of quotes) {
      await run.openDashboardQuote(page, id);
      reopened.push(await shown());
      await toDashboard();
    }
    // The server's copy holds that the analysis failed, not its reference: no reference at all is the right answer.
    const clean = reopened.every((words) => Object.values(words).every((text) => FAILED.test(text) && !/ERR-/.test(text)));
    return { ok: quotes[0] !== quotes[1] && own && clean, detail: { quotes, seen, reopened } };
  }, { expectedStarts: 2 });
}

try {
  await run.start(reply());
  await refusedReAnalyse();
  await reAnalyseThatCannotStart();
  await twoFailedQuotesInOneTab();
  const saves = run.saves.totals();
  if (!process.argv[2]) cases.check("savesStayUnderTheLimit", run.saves.most() <= MOST_SAVES_PER_BROWSER, saves);

  result.failed = failed;
  if (failed.length) throw new Error("analysis-refused checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
