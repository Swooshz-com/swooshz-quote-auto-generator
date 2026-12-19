// What an analysis or a Re message leaves when it does not go well (#209). An analysis the server refuses, one that fails
// and one that cannot start keep the quote on its card, with Confirm working, without a refresh. A kept analysis is found
// again by Re-Analyse in the clarification questions, after a refresh where the page cannot tell its files apart, and
// after staff sign in again while it runs. A Re message keeps its job through server errors. Two quotes whose first
// analysis failed in one tab never show each other's reference (#250). Every case counts the job starts and AI calls.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import fs from "node:fs/promises";
import path from "node:path";
import { signIn } from "./internal-password-browser-test.mjs";
import { AnalysisCases, JOB_STATUS, basisArrived, json, line, outcome, proxyPage, reply, settled } from "./lib/analysis-cases.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("analysis-refused");
const cases = new AnalysisCases(run, process.argv[2] || "");
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const START = "**/api/jobs";
const MOST_SAVES_PER_BROWSER = 24;

// The Quote Basis card as staff see it: its rows, the analysed line on screen, and whether its step tab opens.
const card = (page) => page.evaluate((id) => {
  const row = document.querySelector(`#basisReviewSurface li[data-basis-key="${id}"]`);
  const tab = document.querySelector('button[data-side-panel="basis"]');
  return { rows: [...document.querySelectorAll("#basisReviewSurface li[data-basis-key]")].map((item) => item.innerText.replace(/\s+/g, " ").trim()).join(" | "), line: Boolean(row && row.getClientRects().length),
    questions: document.querySelectorAll("#basisReviewSurface [data-clarification-index]").length,
    tabOpen: !tab.disabled && tab.getAttribute("aria-disabled") !== "true" };
}, line.id);
const sameCard = (before, after) => before.line && after.line && after.tabOpen && after.rows === before.rows;
const quoteReady = async (page) => {
  await run.buildToBasis(page);
  await run.tickOpenLines(page);
  await settled(page);
  return card(page);
};
const said = (page) => page.waitForFunction(() => document.querySelector("#stepMessagePopup")?.hidden === false
  || !elements.aiFailureBanner.hidden, null, { timeout: 60000 });
const confirmOpensOutput = async (page) => {
  await page.locator("#sideNextButton").click();
  await page.waitForFunction(() => !appIsBusy() && (state.basisConfirmed || document.querySelector("#stepMessagePopup")?.hidden === false), null, { timeout: 30000 });
  return page.evaluate(() => state.basisConfirmed && state.activeSidePanel === "output" && state.outputRows.length > 0);
};
// The finished job as the server's own starter draft answers when the AI fails, which the mock AI never gives.
const aiFailedJob = (reference) => (job) => ({ ...job, result: { ...job.result, source: "local", ai_failed: true, error_reference: reference } });

async function refusedReAnalyse() {
  // The server's own refusals: an analysis with nothing to quote, and one whose AI call fails.
  const refusals = {
    nothingToQuote: { scenario: reply({ quote_basis_sections: [], line_items: [] }), pattern: /Code: DESIGN_REQUIRED\.$/ },
    aiError: { scenario: {}, pattern: /^AI analysis failed\. .+ Reference: ERR-[0-9A-F]{8}\. Code: ANALYSIS_FAILED\.$/, expectedCalls: 1,
      refreshes: [false, true] },
    starterDraft: { finish: aiFailedJob("ERR-0000ABCD"), pattern: /Reference: ERR-0000ABCD\. Code: ANALYSIS_FAILED\.$/ },
    changedReference: { finish: (job) => ({ ...job, result: { ...job.result, pricing_reference_basis: { ...job.result.pricing_reference_basis, digest_sha256: "0".repeat(64) } } }),
      pattern: /Code: PRICING_REFERENCE_UNAVAILABLE\.$/, confirm: false },
  };
  for (const [name, { scenario, finish, pattern, confirm = true, expectedCalls = 2, refreshes = [false] }] of Object.entries(refusals)) {
    for (const refresh of refreshes) {
      await testCase(`refusedReAnalyseKeepsTheCard:${name}:${refresh ? "afterRefresh" : "noRefresh"}`, async (page) => {
        const before = await quoteReady(page);
        if (scenario) await run.setScenario(scenario);
        try {
          const release = await cases.holdStatus(page, finish);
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
        const confirmed = confirm ? await confirmOpensOutput(page) : null;
        return { ok: sameCard(before, after) && seen.stage === "basis_review" && !seen.aiFailed && !seen.job && pattern.test(seen.popup || seen.banner)
          && confirmed !== false, detail: { before, after, seen, confirmed } };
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

async function keptAnalysis() {
  const FILES_CHANGED = /files or details changed after the last analysis started/;
  // Re-Analyse in the questions step, nothing changed: the kept analysis is read, with no note and no third analysis.
  await testCase("reAnalyseInTheQuestionsUsesTheKeptAnalysis", async (page, starts) => {
    const limit = await cases.answeredToLimit(page, "1 metre");
    await page.locator("#analyseAgainButton").click();
    await page.waitForFunction(() => !elements.analysisConfirmModal.hidden || state.isAnalysisRunning || state.lineItems.length, null, { timeout: 20000 });
    const pressed = await outcome(page);
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 30000 }).catch(() => {});
    await settled(page);
    const after = await outcome(page);
    return { ok: limit.job === starts[1] && !pressed.confirmOpen && !FILES_CHANGED.test(pressed.popup) && basisArrived(after), detail: { limit, pressed, after } };
  }, { expectedStarts: 2 });

  // A refresh keeps the job when there is nothing to compare: one the earlier build started holds no digest of its
  // inputs, and a file whose content has not loaded yet cannot be told apart. The saved copy is changed as the page opens.
  const copies = {
    jobWithoutDigest: () => {
      for (const key of Object.keys(localStorage).filter((name) => name.startsWith("swooshz_quote_session_v2:"))) {
        const saved = JSON.parse(localStorage.getItem(key));
        if (!saved?.activeJob) continue;
        delete saved.activeJob.inputSignature;
        localStorage.setItem(key, JSON.stringify(saved));
      }
    },
    fileNotToldApart: () => {
      for (const key of Object.keys(localStorage).filter((name) => name.startsWith("swooshz_quote_session_v2:"))) {
        const saved = JSON.parse(localStorage.getItem(key));
        if (!saved?.activeJob) continue;
        saved.images.forEach((image) => { image.content_fingerprint = ""; });
        localStorage.setItem(key, JSON.stringify(saved));
      }
      IDBFactory.prototype.open = () => { throw new Error("Synthetic file store not ready"); };
    },
  };
  for (const [name, change] of Object.entries(copies)) {
    await testCase(`refreshKeepsAJobItCannotCompare:${name}`, async (page, starts) => {
      const release = await cases.holdStatus(page);
      await cases.start(page);
      await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
      const digest = await page.evaluate(() => state.activeJob.inputSignature);
      await page.addInitScript(change);
      // The server's own copy of the files is not there yet either.
      await page.route(/\/api\/quote-sessions\/[^/?]+(\?.*)?$/, (route) => (route.request().method() === "GET" ? route.abort("connectionreset") : route.fallback()));
      await page.reload();
      await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
      const resumed = await page.evaluate(() => ({ job: state.activeJob?.id || "", saved: state.activeJob?.inputSignature || "", now: analysisInputSignature(state.activeJob?.analysisMode) }));
      release();
      await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
      const after = await outcome(page);
      return { ok: Boolean(digest) && (name === "jobWithoutDigest" ? !resumed.saved : resumed.saved === digest && !resumed.now) && resumed.job === starts[0]
        && after.lines.includes(line.id) && after.items > 0 && !after.job && !FILES_CHANGED.test(after.popup), detail: { digest, resumed, after } };
    });
  }
}

// The session ends while an analysis runs: staff sign in again in the same tab and its result arrives on the quote.
async function signInDuringAnAnalysis() {
  const signInAgain = async (page) => {
    await signIn(page, run.server.baseUrl);
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
  };
  const onQuote = (page) => page.evaluate(() => state.activeAppView);
  for (const [name, { refresh = false, finish, again = false }] of Object.entries({
    whileItRuns: {}, refreshedPage: { refresh: true }, failedMeanwhile: { finish: aiFailedJob("ERR-0000ABCD"), again: true } })) {
    await testCase(`signInKeepsTheAnalysis:${name}`, async (page, starts) => {
      const before = again ? await quoteReady(page) : null;
      const release = await cases.holdStatus(page, finish);
      if (again) await cases.reAnalyse(page);
      else await cases.start(page);
      await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
      await page.context().clearCookies();
      // The page goes to sign-in by itself; a refresh gets the server's own "Sign in required" page.
      if (refresh) {
        await page.reload();
        await page.getByText("Sign in required").waitFor({ timeout: 30000 });
      } else await page.waitForURL((url) => url.pathname === "/login", { timeout: 30000 });
      await signInAgain(page);
      const resumed = await outcome(page);
      release();
      await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
      await settled(page);
      const after = await outcome(page);
      const view = await onQuote(page);
      const left = again ? sameCard(before, await card(page)) && /Reference: ERR-0000ABCD\./.test(after.popup) : basisArrived(after);
      return { ok: resumed.running && resumed.job === starts.at(-1) && view === "quote" && left, detail: { resumed, after, view } };
    }, { expectedStarts: again ? 2 : 1 });
  }
  // The server no longer knows the job: staff are told, the quote stays, and the page starts nothing by itself.
  await testCase("signInKeepsTheAnalysis:jobGone", async (page) => {
    const before = await quoteReady(page);
    await cases.holdStatus(page);
    await cases.reAnalyse(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    await page.context().clearCookies();
    await page.waitForURL((url) => url.pathname === "/login", { timeout: 30000 });
    await page.unroute(JOB_STATUS);
    await page.route(JOB_STATUS, json(404, { error: "Not found" }));
    await signInAgain(page);
    await said(page);
    await settled(page);
    const after = await outcome(page);
    return { ok: sameCard(before, await card(page)) && !after.job && /^AI analysis failed\./.test(after.popup), detail: { after } };
  }, { expectedStarts: 2 });
}

async function reMessages() {
  const replacement = { text: "sqm synthetic carpet tile - red", tag: null, quantity: null, unit: null };
  const openRe = async (page) => {
    await quoteReady(page);
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify(replacement));
    await page.locator("#basisReviewSurface [data-revise-section]").first().click();
    await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#basisChatPrompt").fill("should be red");
  };
  const chat = (page) => page.evaluate(() => ({ job: state.activeJob?.type || "", text: elements.basisChatMessages.innerText,
    typing: Boolean(document.querySelector("[data-basis-chat-typing]")), proposal: state.basisChat.proposal?.replacement_line?.text || "",
    apply: !elements.basisChatProposalActions.hidden && !elements.basisChatApplyButton.disabled }));
  const answered = async (page) => {
    await page.waitForFunction(() => !elements.basisChatProposalActions.hidden && !elements.basisChatApplyButton.disabled
      || state.basisChat.completionNotice?.kind === "error", null, { timeout: 60000 }).catch(() => {});
    return chat(page);
  };
  const arrived = (seen) => seen.apply && !seen.job;
  await run.setScenario({ ...reply(), basis_chat_reply: true });
  await run.restartServer();
  const statusAnswers = { serverError500: json(500, { status: "failed", errors: ["Synthetic server error"] }), gateway502: proxyPage(502), proxyPage200: proxyPage(200) };
  for (const [name, answer] of Object.entries(statusAnswers)) {
    await testCase(`reKeepsItsJob:${name}`, async (page) => {
      await openRe(page);
      let bad = 0;
      await page.route(JOB_STATUS, (route) => (bad < 2 ? (bad += 1, answer(route)) : route.continue()));
      await page.locator("#basisChatSendButton").click();
      const seen = await answered(page);
      return { ok: bad === 2 && arrived(seen), detail: { bad, seen } };
    }, { expectedStarts: 2, expectedCalls: 1 });
  }
  // The server had the message, and its answer to the start was a gateway's.
  await testCase("reKeepsItsJob:lostStartAnswer", async (page) => {
    await openRe(page);
    await page.route(START, async (route) => { await route.fetch(); await proxyPage(502)(route); });
    await page.locator("#basisChatSendButton").click();
    const seen = await answered(page);
    return { ok: arrived(seen), detail: { seen } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // No answer up to the limit: the chat says so and keeps the job, and a refresh reads the reply. Nothing is sent again.
  await testCase("reKeepsItsJob:atTheLimitThenRefresh", async (page) => {
    await openRe(page);
    await page.route(JOB_STATUS, proxyPage(502));
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => /Refresh the page to check it again/.test(elements.basisChatMessages.innerText)
      || state.basisChat.completionNotice?.kind === "error", null, { timeout: 60000 });
    const limit = await chat(page);
    await page.unroute(JOB_STATUS);
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
    const after = await answered(page);
    return { ok: limit.job === "basis_chat" && !limit.typing && /Code: RESULT_NOT_READY\./.test(limit.text) && arrived(after), detail: { limit, after } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // Refreshed before the start was answered, and the first lookup meets a server error.
  await testCase("reKeepsItsJob:lookupAfterRefresh", async (page) => {
    await openRe(page);
    let sent = null;
    const reached = new Promise((resolve) => { sent = resolve; });
    await page.route(START, async (route) => { await route.fetch(); sent(); });
    await page.locator("#basisChatSendButton").click();
    await reached;
    let bad = 0;
    await page.route(JOB_STATUS, (route) => (bad < 1 ? (bad += 1, proxyPage(502)(route)) : route.continue()));
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
    const after = await answered(page);
    return { ok: bad === 1 && arrived(after), detail: { bad, after } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  await run.setScenario(reply());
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
  await keptAnalysis();
  await signInDuringAnAnalysis();
  await twoFailedQuotesInOneTab();
  const saves = run.saves.totals();
  if (!process.argv[2]) cases.check("savesStayUnderTheLimit", run.saves.most() <= MOST_SAVES_PER_BROWSER, saves);
  await reMessages();

  result.failed = failed;
  if (failed.length) throw new Error("analysis refusal checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
