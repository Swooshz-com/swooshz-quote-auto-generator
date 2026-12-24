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
// Run one group of cases by its name, or any case by part of its name; with neither, everything runs.
const GROUPS = { analysis: [keptAnalysis, signInDuringAnAnalysis], messages: [reMessages] };
const group = GROUPS[process.argv[2]];
const only = group ? "" : process.argv[2] || "";
const cases = new AnalysisCases(run, only);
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
  // An answer typed over in the questions is a change: the kept analysis, made from the old answer, is not used.
  await testCase("reAnalyseInTheQuestionsReadsTheTypedAnswer", async (page, starts, sent) => {
    const limit = await cases.answeredToLimit(page, "1 metre");
    await page.locator("#basisReviewSurface [data-clarification-index]").first().fill("3 metres");
    await page.locator("#analyseAgainButton").click();
    await page.waitForFunction(() => !elements.analysisConfirmModal.hidden || state.lineItems.length, null, { timeout: 20000 });
    const pressed = await outcome(page);
    if (pressed.confirmOpen) await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    const answers = JSON.parse(sent.at(-1)).payload.blocking_clarification_questions.map((question) => question.answer);
    return { ok: limit.job === starts[1] && pressed.confirmOpen && FILES_CHANGED.test(pressed.popup) && answers.join() === "3 metres"
      && (await outcome(page)).lines.includes(line.id), detail: { limit, pressed, answers } };
  }, { expectedStarts: 3 });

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

  // Only questions so far: Next from Customer and from Quote Company moves on and keeps them, also after a refresh and
  // on another computer, as no file changed. A file added since is asked about first.
  const nextFrom = async (page, panel) => {
    await run.openPanel(page, panel);
    await page.locator("#sideNextButton").click();
    await page.waitForFunction((from) => !elements.quoteDependencyConfirmModal.hidden || !elements.analysisConfirmModal.hidden
      || (state.activeSidePanel !== from && !appIsBusy()), panel, { timeout: 30000 });
    const seen = await page.evaluate(() => ({ asked: elements.quoteDependencyConfirmModal.hidden ? "" : elements.quoteDependencyConfirmTitle.textContent.trim(),
      panel: state.activeSidePanel, questions: state.blockingClarificationQuestions.length }));
    if (seen.asked) await page.keyboard.press("Escape");
    if (!await page.locator("#analysisConfirmModal").isHidden()) await page.keyboard.press("Escape");
    return seen;
  };
  // The server keeps a file's name cut to 180 characters, so another computer gets a longer one back shorter, and a
  // refresh compares the page's own with it: neither is a changed file, so no save sends the files again.
  const longName = "r".repeat(190) + ".png";
  for (const where of ["sameTab", "refreshed", "openedElsewhere", "longFileNameElsewhere", "longFileNameRefreshed"]) {
    await testCase(`questionsOnlyNextAsksNothing:${where}`, async (firstPage) => {
      let page = firstPage;
      const long = where.startsWith("longFileName");
      const elsewhere = ["openedElsewhere", "longFileNameElsewhere"].includes(where);
      const references = long ? [{ name: longName, mimeType: "image/png", buffer: await run.png(page, 640, 480) }] : [];
      await cases.askQuestions(page, () => cases.start(page, { references }));
      if (elsewhere) {
        await run.openPanel(page, "customer");
        await settled(page);
        const quote = await page.evaluate(() => state.quoteSessionId);
        page = await run.signedInPage();
        await run.openDashboardQuote(page, quote);
        await settled(page);
      }
      if (["refreshed", "longFileNameRefreshed"].includes(where)) {
        await page.reload();
        await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && state.blockingClarificationQuestions.length, null, { timeout: 60000 });
        await settled(page);
      }
      const name = await page.evaluate(() => state.images.at(-1).name);
      const filesSent = [];
      page.on("request", (request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname === "/api/quote-sessions" && request.postDataJSON()?.draft_files) filesSent.push(where);
      });
      const steps = [await nextFrom(page, "customer"), await nextFrom(page, "quote_company")];
      await settled(page);
      const after = await outcome(page);
      if (page !== firstPage) await page.context().close();
      return { ok: steps.every((step) => !step.asked && step.questions === 1) && after.questions.length === 1
        && !filesSent.length && (!long || name === (elsewhere ? longName.slice(0, 180) : longName)), detail: { steps, after, name, filesSent } };
    });
  }
  const addRender = async (page) => {
    await run.openPanel(page, "images");
    await page.locator("#imageInput").setInputFiles({ name: "added-render.png", mimeType: "image/png", buffer: await run.png(page, 640, 480) });
    await page.locator("#fileList .file-item").nth(1).waitFor({ state: "visible" });
    await settled(page);
  };
  // A finished quote gets a second render and Re-Analyse, which only asks: the questions already read both renders.
  await testCase("questionsOnlyNextAsksNothing:reAnalysedWithAnAddedFile", async (page) => {
    await quoteReady(page);
    await addRender(page);
    await run.openPanel(page, "basis");
    await cases.askQuestions(page, () => cases.reAnalyse(page));
    const steps = [await nextFrom(page, "customer"), await nextFrom(page, "quote_company")];
    return { ok: steps.every((step) => !step.asked && step.questions === 1), detail: { steps } };
  }, { expectedStarts: 2 });
  await testCase("questionsOnlyNextAsksNothing:fileAddedIsAsked", async (page) => {
    await cases.askQuestions(page);
    await addRender(page);
    const step = await nextFrom(page, "customer");
    return { ok: step.asked === "Apply changed reference files?" && step.questions === 1, detail: { step } };
  });

  // The list of files the questions were asked about is saved with its quote only while they are open: neither the next
  // quote in this tab nor the same quote once they are answered has it (PR 688 G2 L2).
  const savedList = async (page) => {
    await settled(page);
    const quote = await page.evaluate(() => state.quoteSessionId);
    const saved = (await (await page.request.get(`${run.server.baseUrl}/api/quote-sessions/${quote}`)).json()).quote_session;
    return { quote, questions: saved.draft_state.blockingClarificationQuestions.length, list: saved.draft_state.clarificationFileSignature };
  };
  await testCase("questionsFileListStaysWithThem:nextQuote", async (page) => {
    await cases.askQuestions(page);
    const asked = await savedList(page);
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 60000 });
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await page.locator("#imageInput").setInputFiles({ name: "next-render.png", mimeType: "image/png", buffer: await run.png(page, 640, 480) });
    await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
    await page.locator("#sideNextButton").click();
    await page.locator("#clientNameEditor").fill("Next Synthetic Customer");
    await page.waitForFunction(() => state.quoteSessionId && state.pricingDraftVersion !== "create", null, { timeout: 30000 });
    const next = await savedList(page);
    return { ok: asked.questions === 1 && asked.list.includes(":sha256:") && next.quote !== asked.quote && next.questions === 0 && next.list === "", detail: { asked, next } };
  });
  await testCase("questionsFileListStaysWithThem:answered", async (page) => {
    await cases.askQuestions(page);
    const asked = await savedList(page);
    await cases.answerQuestions(page, "1 metre");
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 60000 });
    const after = await savedList(page);
    return { ok: asked.list.includes(":sha256:") && after.quote === asked.quote && after.questions === 0 && after.list === "", detail: { asked, after } };
  }, { expectedStarts: 2 });
}

const signInAgain = async (page, ...account) => {
  await signIn(page, run.server.baseUrl, ...account);
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
};

// The session ends while an analysis runs: staff sign in again in the same tab and its result arrives on the quote.
async function signInDuringAnAnalysis() {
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
  const lineOf = (page, index = 0) => page.locator("#basisReviewSurface [data-revise-section]").nth(index);
  const nextReply = (content) => fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify(content));
  const openRe = async (page, content = replacement) => {
    await quoteReady(page);
    await nextReply(content);
    await lineOf(page).click();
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
  const UNREAD = /^The AI reply about "\[ sqm synthetic carpet tile \]" could not be read\. It may still be running\. .+ Code: RESULT_NOT_READY\.$/;
  const popup = (page) => page.evaluate(() => (document.querySelector("#stepMessagePopup")?.hidden === false ? document.querySelector("#stepMessagePopup").innerText.trim() : ""));
  // Whether staff can carry on: nothing runs, and these controls work.
  const usable = (page) => page.evaluate(() => !appIsBusy()
    && ["#sideNextButton", "#sideBackButton", "#analyseAgainButton", "#backToDashboardButton", "#settingsButton"].every((id) => !document.querySelector(id).disabled));
  // The message is sent, the chat closed while its reply is awaited, and the status answers stay bad up to the limit.
  const closedToLimit = async (page) => {
    await page.route(JOB_STATUS, proxyPage(502));
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "running", null, { timeout: 30000 });
    await page.locator("#basisChatCloseButton").click();
    await page.waitForFunction(() => document.querySelector("#stepMessagePopup")?.hidden === false || state.basisChat.completionNotice?.kind === "error", null, { timeout: 25000 }).catch(() => {});
    const limit = { popup: await popup(page), usable: await usable(page), job: (await chat(page)).job };
    await page.unroute(JOB_STATUS);
    return limit;
  };
  const told = (limit) => UNREAD.test(limit.popup) && limit.usable && limit.job === "basis_chat";
  // The chat is closed: the popup says so, the page works, and Re on that line shows the message and reads its reply.
  await testCase("reAtTheLimitWithTheChatClosed:carryOnThenRe", async (page) => {
    await openRe(page);
    const limit = await closedToLimit(page);
    if (limit.usable) {
      await run.openPanel(page, "customer");
      await run.openPanel(page, "basis");
    }
    await lineOf(page).click();
    const after = await answered(page);
    return { ok: told(limit) && arrived(after) && after.text.includes("should be red") && !await popup(page) && await usable(page), detail: { limit, after } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // Still no answer when it is checked again, now after a refresh: the page says so again and is free again.
  await testCase("reAtTheLimitWithTheChatClosed:refreshedAndStillNoAnswer", async (page) => {
    await openRe(page);
    const limit = await closedToLimit(page);
    await page.route(JOB_STATUS, proxyPage(502));
    await page.reload();
    await page.waitForFunction(() => document.querySelector("#stepMessagePopup")?.hidden === false, null, { timeout: 40000 }).catch(() => {});
    const again = { popup: await popup(page), usable: await usable(page), job: (await chat(page)).job };
    await page.unroute(JOB_STATUS);
    await lineOf(page).click();
    const after = await answered(page);
    return { ok: told(limit) && told(again) && arrived(after), detail: { limit, again, after } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // The quote changes first: staff are told the reply is not used, and a new message can be sent on the line.
  const DROPPED = /^The reply to your last Re message was not used/;
  const canSendAgain = async (page) => {
    await lineOf(page).click();
    await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
    return page.evaluate(() => !elements.basisChatPrompt.disabled && !elements.basisChatSendButton.disabled && !state.activeJob);
  };
  await testCase("reAtTheLimitWithTheChatClosed:lineChanged", async (page) => {
    await openRe(page);
    const limit = await closedToLimit(page);
    if (limit.usable) await run.tag(page, line.id, "Exclude");
    const said = await popup(page);
    return { ok: told(limit) && DROPPED.test(said) && await canSendAgain(page), detail: { limit, said } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // Re-Analyse takes its place: the page stays locked while that runs, as always, and its result arrives.
  await testCase("reAtTheLimitWithTheChatClosed:reAnalysed", async (page) => {
    await openRe(page);
    const limit = await closedToLimit(page);
    const release = await cases.holdStatus(page);
    if (limit.usable) await cases.reAnalyse(page);
    const said = await popup(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running", null, { timeout: 30000 });
    const locked = !await usable(page);
    release();
    await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    const after = await outcome(page);
    return { ok: told(limit) && DROPPED.test(said) && locked && after.lines.includes(line.id) && !after.job && await canSendAgain(page), detail: { limit, said, locked, after } };
  }, { expectedStarts: 3, expectedCalls: 2 });
  // Re on another line would drop the kept message without a word, so it names the line to check first.
  await testCase("reAtTheLimitWithTheChatClosed:anotherLine", async (page) => {
    const two = reply();
    two.raw.quote_basis_sections[0].lines.push({ ...two.raw.quote_basis_sections[0].lines[0], id: "counter", text: "nos. synthetic counter", quantity: 1, unit: "nos", pricing_keyword: "" });
    await run.setScenario(two);
    try { await openRe(page); } finally { await run.setScenario(reply()); }
    const limit = await closedToLimit(page);
    await lineOf(page, 1).click();
    const other = { popup: await popup(page), open: await page.locator("#basisChatOverlay.is-open").isVisible() };
    if (other.open) await page.locator("#basisChatCloseButton").click();
    // Closed with its x, then pressed once more: it is said again.
    if (other.popup) await page.locator("#stepMessagePopupClose").click();
    const closed = !await popup(page);
    await lineOf(page, 1).click();
    const again = await popup(page);
    if (again) await page.locator("#stepMessagePopupClose").click();
    await lineOf(page).click();
    const after = await answered(page);
    const names = (text) => /"\[ sqm synthetic carpet tile \]".+Press Re on that line first/.test(text);
    return { ok: told(limit) && !other.open && names(other.popup) && closed && names(again) && arrived(after), detail: { limit, other, closed, again, after } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // The session ends while a Re message is answered. The same person signs in again in the tab and reads its reply; the
  // message is never sent again, also when its start was what the ended session refused. Nobody else sees any of it.
  const running = (page) => page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "running"
    && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  const toSignIn = (page) => page.waitForURL((url) => url.pathname === "/login", { timeout: 30000 });
  for (const refresh of [false, true]) {
    await testCase(`signInKeepsTheReply:${refresh ? "refreshedPage" : "whileItIsAnswered"}`, async (page) => {
      await openRe(page);
      const release = await cases.holdStatus(page);
      await page.locator("#basisChatSendButton").click();
      await running(page);
      await page.context().clearCookies();
      if (refresh) {
        await page.reload();
        await page.getByText("Sign in required").waitFor({ timeout: 30000 });
      } else await toSignIn(page);
      await signInAgain(page);
      const resumed = await chat(page);
      release();
      const after = await answered(page);
      const open = await page.locator("#basisChatOverlay.is-open").isVisible();
      return { ok: resumed.job === "basis_chat" && open && arrived(after) && after.text.includes("should be red"), detail: { resumed, after, open } };
    }, { expectedStarts: 2, expectedCalls: 1 });
  }
  // The reply has arrived and waits for Apply, the chat closed, when the session ends at the next step. The same person
  // signs in again in the tab, finds the reply on its line and applies it. Nothing is sent again.
  const replyArrivedThenSessionEnds = async (page, content) => {
    await openRe(page, content);
    await page.locator("#basisChatSendButton").click();
    if (content) await page.waitForFunction(() => state.basisChat.completionNotice?.kind === "clarification", null, { timeout: 60000 });
    const arrivedFirst = Boolean(content) || arrived(await answered(page));
    await page.locator("#basisChatCloseButton").click();
    await settled(page);
    await page.context().clearCookies();
    await page.locator('button[data-side-panel="customer"]').first().click();
    await toSignIn(page);
    return arrivedFirst;
  };
  await testCase("signInKeepsTheReply:arrivedNotApplied", async (page) => {
    const arrivedFirst = await replyArrivedThenSessionEnds(page);
    await signInAgain(page);
    await settled(page);
    const view = await page.evaluate(() => state.activeAppView);
    if (view === "quote") await run.openPanel(page, "basis");
    if (view === "quote") await lineOf(page).click();
    const after = await answered(page);
    // What staff see of the reply: its card, with the line it would write.
    const shown = await page.evaluate(() => (elements.basisChatProposal.hidden ? "" : elements.basisChatProposal.innerText.replace(/\s+/g, " ").trim()));
    if (after.apply) await page.locator("#basisChatApplyButton").click();
    await settled(page);
    const applied = await page.evaluate(() => state.quoteBasisSections.flatMap((section) => section.lines || []).map((row) => row.text));
    return { ok: arrivedFirst && view === "quote" && after.apply && shown.includes(replacement.text) && applied.includes(replacement.text),
      detail: { view, after, shown, applied } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // The reply was a question back: it is on its line again, and the answer to it goes on from there.
  await testCase("signInKeepsTheReply:arrivedWithAQuestion", async (page, starts, sent) => {
    const question = "Which synthetic red?";
    await replyArrivedThenSessionEnds(page, { question });
    await signInAgain(page);
    await settled(page);
    const view = await page.evaluate(() => state.activeAppView);
    if (view !== "quote") return { ok: false, detail: { view } };
    await run.openPanel(page, "basis");
    await lineOf(page).click();
    const shown = (await chat(page)).text.includes(question);
    await nextReply(replacement);
    await page.locator("#basisChatPrompt").fill("the dark one");
    await page.locator("#basisChatSendButton").click();
    const after = await answered(page);
    const continues = JSON.parse(sent.at(-1)).payload.basis_chat.continues_job_id;
    return { ok: shown && arrived(after) && continues === starts[1], detail: { view, shown, after, continues } };
  }, { expectedStarts: 3, expectedCalls: 1 });
  await testCase("signInKeepsTheReply:arrivedAnotherPerson", async (page) => {
    const arrivedFirst = await replyArrivedThenSessionEnds(page);
    await signInAgain(page, "alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password");
    await settled(page);
    const seen = await page.evaluate(() => ({ proposal: state.basisChat.proposal, line: state.basisChat.line, view: state.activeAppView,
      kept: Object.keys(localStorage).filter((key) => localStorage.getItem(key).includes("synthetic carpet tile - red")) }));
    return { ok: arrivedFirst && !seen.proposal && !seen.line && seen.view === "dashboard" && !seen.kept.length, detail: { seen } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  await testCase("signInKeepsTheReply:startRefused", async (page) => {
    await openRe(page);
    await page.context().clearCookies();
    await page.locator("#basisChatSendButton").click();
    await toSignIn(page);
    await signInAgain(page);
    const after = await answered(page);
    return { ok: !after.job && !after.apply && after.text.includes("should be red") && /Code: [A-Z_]+\./.test(after.text) && await usable(page), detail: { after } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  await testCase("signInKeepsTheReply:anotherPerson", async (page) => {
    await openRe(page);
    await cases.holdStatus(page);
    await page.locator("#basisChatSendButton").click();
    await running(page);
    await page.context().clearCookies();
    await toSignIn(page);
    await signInAgain(page, "alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password");
    await settled(page);
    const seen = await page.evaluate(() => ({ job: state.activeJob, line: state.basisChat.line, view: state.activeAppView, chat: elements.basisChatOverlay.hidden,
      kept: Object.keys(localStorage).filter((key) => localStorage.getItem(key).includes("should be red")) }));
    return { ok: !seen.job && !seen.line && seen.view === "dashboard" && seen.chat && !seen.kept.length, detail: { seen } };
  }, { expectedStarts: 2, expectedCalls: 1 });
  // No answer up to the limit: the chat says so and keeps the job, and a refresh reads the reply. Nothing is sent again.
  await testCase("reKeepsItsJob:atTheLimitThenRefresh", async (page) => {
    await openRe(page);
    await page.route(JOB_STATUS, proxyPage(502));
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => /The AI reply about .+ could not be read/.test(elements.basisChatMessages.innerText)
      || state.basisChat.completionNotice?.kind === "error", null, { timeout: 60000 });
    const limit = { ...await chat(page), usable: await usable(page), canSend: await page.locator("#basisChatSendButton").isEnabled() };
    await page.unroute(JOB_STATUS);
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
    const after = await answered(page);
    return { ok: limit.job === "basis_chat" && limit.usable && !limit.canSend && !limit.typing && /Code: RESULT_NOT_READY\./.test(limit.text) && arrived(after), detail: { limit, after } };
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
  for (const part of group || Object.values(GROUPS).flat()) await part();
  const saves = run.saves.totals();
  if (!only) cases.check("savesStayUnderTheLimit", run.saves.most() <= MOST_SAVES_PER_BROWSER, saves);

  result.failed = failed;
  if (failed.length) throw new Error("analysis-kept checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
