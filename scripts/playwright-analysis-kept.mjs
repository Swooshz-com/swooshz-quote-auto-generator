// An AI job the page keeps when an answer about it goes wrong (#209). A kept analysis is found again by Re-Analyse in the
// clarification questions, after a refresh where the page cannot tell its files apart, and after staff sign in again
// while it runs. A Re message keeps its job through server errors. Every case counts the job starts and AI calls.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import fs from "node:fs/promises";
import path from "node:path";
import { signIn } from "./internal-password-browser-test.mjs";
import { AnalysisCases, JOB_STATUS, aiFailedJob, basisArrived, card, json, line, outcome, proxyPage, reply, said, sameCard, settled } from "./lib/analysis-cases.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("analysis-kept");
const cases = new AnalysisCases(run, process.argv[2] || "");
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const quoteReady = cases.quoteReady.bind(cases);
const START = "**/api/jobs";
const MOST_SAVES_PER_BROWSER = 24;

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
}

try {
  // The server reads at its start that a Re message is answered from basis-chat-reply.json.
  await run.start({ ...reply(), basis_chat_reply: true });
  await keptAnalysis();
  await signInDuringAnAnalysis();
  await reMessages();
  const saves = run.saves.totals();
  if (!process.argv[2]) cases.check("savesStayUnderTheLimit", run.saves.most() <= MOST_SAVES_PER_BROWSER, saves);

  result.failed = failed;
  if (failed.length) throw new Error("analysis-kept checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
