// Logging out does not lose unsaved work without a word (#209 rows 10, 11 and 17). Logout saves the open quote first;
// what cannot be saved is asked about in the small window Reset Draft uses. Cancel leaves everything as it was and
// signed in; Log out anyway signs out and leaves nothing in the browser. With nothing unsaved, Logout asks nothing.
// The files' own cases are in playwright-saved-file-list.mjs (logout), a refused quote's in playwright-stale-quote-saves.mjs
// and another tab's refused quote in playwright-tab-recovery.mjs.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import fs from "node:fs/promises";
import path from "node:path";
import { AnalysisCases, basisArrived, json, outcome, reply, settled } from "./lib/analysis-cases.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("logout-keeps-work");
const cases = new AnalysisCases(run, process.argv[2] || "");
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const SAVES = "**/api/quote-sessions";
const LAST_CHANGES = "Your last changes to this quote are not saved and will be lost.";
const ANALYSIS = "The analysis is still running and its answer will be lost.";
const REPLY = "The AI's reply to your Re message will be lost.";
const OTHER_TAB = "Work in another tab is not saved and will be lost.";

const customer = (page) => page.evaluate(() => elements.clientName.value);
const typeCustomer = async (page, name) => {
  await run.openPanel(page, "customer");
  await settled(page);
  await page.locator("#clientNameEditor").fill(name);
};
const savedQuote = async (id) => (await run.record(id)).draft_state;
const quoteId = (page) => page.evaluate(() => state.quoteSessionId);
const onlyPosts = (handler) => (route) => (route.request().method() === "POST" ? handler(route) : route.fallback());
// A quote with its lines ticked and saved: the ticks go to the server with the step staff leave.
const savedQuoteReady = async (page) => {
  await cases.quoteReady(page);
  await run.openPanel(page, "customer");
  await settled(page);
  await run.openPanel(page, "basis");
};
const otherTab = (page) => LogoutPage.otherWindow(run, page);

async function saving() {
  await testCase("nothingUnsavedAsksNothing", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    const id = await quoteId(page);
    const fromTheQuote = await logout.press();
    await logout.signInAgain(run.server.baseUrl);
    await run.openDashboardQuote(page, id);
    const reopened = await logout.press();
    await logout.signInAgain(run.server.baseUrl);
    await run.openDashboardQuote(page, id);
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
    const fromTheDashboard = await logout.press();
    const quiet = (seen) => seen.signedOut && !seen.savingShown && !seen.saves;
    return { ok: [fromTheQuote, reopened, fromTheDashboard].every(quiet), detail: { fromTheQuote, reopened, fromTheDashboard } };
  });

  await testCase("theLastChangeIsSavedFirst", async (page) => {
    const logout = new LogoutPage(page);
    await cases.quoteReady(page);
    const id = await quoteId(page);
    await typeCustomer(page, "Logout Synthetic Customer");
    const pressed = await logout.press();
    return { ok: pressed.signedOut && (await savedQuote(id)).quoteDetails.client.name === "Logout Synthetic Customer"
      && !(await logout.leftBehind()).length, detail: { pressed } };
  });

  // The server refuses the save: the question says why, Cancel keeps the change, and once it answers Logout saves it.
  await testCase("aSaveTheServerFailsIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await cases.quoteReady(page);
    const id = await quoteId(page);
    await page.route(SAVES, onlyPosts(json(503, { status: "failed", errors: ["Synthetic outage"] })));
    await typeCustomer(page, "Kept Synthetic Customer");
    const asked = await logout.press();
    const shots = [];
    for (const [width, height] of [[1440, 900], [375, 812]]) {
      await page.setViewportSize({ width, height });
      shots.push(path.join(run.runRoot, `logout-question-${width}.png`));
      await page.screenshot({ path: shots.at(-1) });
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await logout.cancel();
    const cancelled = { customer: await customer(page), ...await logout.stays() };
    await page.unroute(SAVES);
    const again = await logout.press();
    return { ok: logout.asks(asked, LAST_CHANGES, /^Quote could not be saved\. .+ Code: [A-Z_]+\.$/) && asked.savingShown === "Saving your quote"
      && cancelled.customer === "Kept Synthetic Customer" && cancelled.signedIn && cancelled.focus === "topbarLogoutLink" && !cancelled.dialog
      && again.signedOut && (await savedQuote(id)).quoteDetails.client.name === "Kept Synthetic Customer", detail: { asked, cancelled, again } };
  });

  await testCase("logOutAnywayLosesOnlyWhatWasNamed", async (page) => {
    const logout = new LogoutPage(page);
    await cases.quoteReady(page);
    const id = await quoteId(page);
    const before = (await savedQuote(id)).quoteDetails.client.name;
    await page.route(SAVES, onlyPosts(json(503, { status: "failed", errors: ["Synthetic outage"] })));
    await typeCustomer(page, "Lost Synthetic Customer");
    const asked = await logout.press();
    await logout.anyway();
    return { ok: logout.asks(asked, LAST_CHANGES) && logout.posts === 1 && !(await logout.leftBehind()).length
      && (await savedQuote(id)).quoteDetails.client.name === before, detail: { asked, left: await logout.leftBehind(), posts: logout.posts } };
  });

  // A server that never answers the save: the Saving window ends by itself, and staff can still log out.
  await testCase("aServerThatDoesNotAnswerDoesNotTrapStaff", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    await page.evaluate(() => { if (typeof Logout === "function") Logout.SAVE_LIMIT_MS = 3000; });
    await run.openPanel(page, "customer");
    await settled(page);
    await page.route(SAVES, onlyPosts(() => {}));
    await page.locator("#clientNameEditor").fill("Slow Synthetic Customer");
    const asked = await logout.press();
    await logout.cancel();
    const cancelled = { customer: await customer(page), ...await logout.stays() };
    const again = await logout.press();
    await logout.anyway();
    return { ok: logout.asks(asked, LAST_CHANGES, "Quote could not be saved because the connection was interrupted. Please try again. Code: CONNECTION_LOST.") && asked.savingShown === "Saving your quote"
      && cancelled.customer === "Slow Synthetic Customer" && cancelled.signedIn && !cancelled.busy && again.loss === LAST_CHANGES
      && !(await logout.leftBehind()).length, detail: { asked, cancelled, again } };
  });

  // The sign-in has already ended: staff still choose whether this browser keeps the work for the next sign-in.
  await testCase("anEndedSignInIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await cases.quoteReady(page);
    const id = await quoteId(page);
    await typeCustomer(page, "Ended Synthetic Customer");
    await page.context().clearCookies();
    const asked = await logout.press();
    await logout.cancel();
    await page.waitForURL((url) => url.pathname === "/login", { timeout: 30000 });
    await logout.signInAgain(run.server.baseUrl);
    // The Dashboard opens, with the kept change saved.
    await settled(page);
    const kept = (await savedQuote(id)).quoteDetails.client.name;
    await run.openDashboardQuote(page, id);
    await typeCustomer(page, "Ended Again Synthetic Customer");
    await page.context().clearCookies();
    const again = await logout.press();
    await logout.anyway();
    return { ok: logout.asks(asked, LAST_CHANGES, /^Quote could not be saved\. Please sign in again and try again\. /) && kept === "Ended Synthetic Customer"
      && again.loss === LAST_CHANGES && page.url().endsWith("/signed-out") && !(await logout.leftBehind()).length,
    detail: { asked, kept, again, url: page.url(), left: await logout.leftBehind() } };
  });

  await testCase("aPriceStaffAreStillTypingIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await cases.quoteReady(page);
    await page.locator("#sideNextButton").click();
    await page.waitForFunction(() => state.activeSidePanel === "output" && state.outputRows.length && !appIsBusy(), null, { timeout: 60000 });
    await settled(page);
    await page.locator('#pricingMatchesBody [data-output-edit-field="unit_price_override"]').first().dblclick();
    await page.locator('#pricingMatchesBody [data-output-editor-field="unit_price_override"]').fill("not a price");
    const asked = await logout.press();
    await logout.cancel();
    const cancelled = { typed: await page.locator('#pricingMatchesBody [data-output-editor-field="unit_price_override"]').inputValue(), ...await logout.stays() };
    return { ok: logout.asks(asked, LAST_CHANGES, /\S/) && cancelled.typed === "not a price" && cancelled.signedIn, detail: { asked, cancelled } };
  });

  // Pictures and details on Upload are first saved on the Customer step.
  await testCase("aNewQuoteOnUploadIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    const empty = await page.evaluate(() => state.images.length);
    await page.locator("#imageInput").setInputFiles({ name: "new-render.png", mimeType: "image/png", buffer: await run.png(page, 640, 480) });
    await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
    const asked = await logout.press();
    await logout.cancel();
    const cancelled = { files: await page.evaluate(() => state.images.length), ...await logout.stays() };
    await logout.press();
    await logout.anyway();
    return { ok: empty === 0 && logout.asks(asked, LAST_CHANGES, "A new quote is first saved on the Customer step.") && !asked.saves
      && cancelled.files === 1 && cancelled.signedIn && !(await logout.leftBehind()).length, detail: { asked, cancelled } };
  }, { expectedStarts: 0 });
}

async function aiWork() {
  await testCase("aRunningAnalysisIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    const release = await cases.holdStatus(page);
    await cases.start(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    const asked = await logout.press();
    await logout.cancel();
    const cancelled = await logout.stays();
    release();
    await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    const after = await outcome(page);
    return { ok: logout.asks(asked, ANALYSIS) && cancelled.signedIn && !logout.posts && basisArrived(after), detail: { asked, cancelled, after } };
  });

  // Re-Analyse on a quote that has its lines: Cancel lets it finish; Log out anyway leaves the quote as it was saved.
  await testCase("aRunningReAnalysisIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    const id = await quoteId(page);
    const running = async () => {
      const release = await cases.holdStatus(page);
      await cases.reAnalyse(page);
      await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
      return release;
    };
    const release = await running();
    const asked = await logout.press();
    await logout.cancel();
    const cancelled = await logout.stays();
    release();
    await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    const after = await outcome(page);
    const lines = async () => (await savedQuote(id)).quoteBasisSections.flatMap((section) => section.lines).length;
    const before = await lines();
    await running();
    const again = await logout.press();
    await logout.anyway();
    return { ok: logout.asks(asked, ANALYSIS) && cancelled.signedIn && basisArrived(after) && logout.asks(again, ANALYSIS) && before > 0 && await lines() === before
      && !(await logout.leftBehind()).length, detail: { asked, cancelled, after, again, before, lines: await lines() } };
  }, { expectedStarts: 3 });

  // The answer arrives while the question is open: it is saved, not lost, although staff said yes to losing it.
  await testCase("anAnalysisThatEndsMeanwhileIsSaved", async (page) => {
    const logout = new LogoutPage(page);
    const release = await cases.holdStatus(page);
    await cases.start(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    const id = await quoteId(page);
    const asked = await logout.press();
    release();
    await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
    await logout.anyway();
    const lines = (await savedQuote(id)).quoteBasisSections.flatMap((section) => section.lines).length;
    return { ok: logout.asks(asked, ANALYSIS) && lines > 0, detail: { asked, lines } };
  });

  const openRe = async (page, { saved = true } = {}) => {
    await (saved ? savedQuoteReady(page) : cases.quoteReady(page));
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "sqm synthetic carpet tile - red", tag: null, quantity: null, unit: null }));
    await page.locator("#basisReviewSurface [data-revise-section]").first().click();
    await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#basisChatPrompt").fill("should be red");
  };
  const replyIsThere = (page) => page.waitForFunction(() => !elements.basisChatProposalActions.hidden && !elements.basisChatApplyButton.disabled
    && elements.basisChatProposal.innerText.includes("synthetic carpet tile - red"), null, { timeout: 20000 }).then(() => true, () => false);

  await testCase("aReMessageBeingAnsweredIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await openRe(page);
    const release = await cases.holdStatus(page);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "running", null, { timeout: 30000 });
    const asked = await logout.press();
    await logout.cancel();
    release();
    const arrived = await replyIsThere(page);
    return { ok: logout.asks(asked, REPLY) && arrived && !logout.posts, detail: { asked, arrived } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  // The page saves nothing while it waits for the AI. Once the reply is there, Log out anyway saves the ticks first.
  await testCase("aChangeThatHadToWaitIsSaved", async (page) => {
    const logout = new LogoutPage(page);
    await openRe(page, { saved: false });
    const id = await quoteId(page);
    const ticked = async () => (await savedQuote(id)).quoteBasisSections.flatMap((section) => section.lines).filter((row) => row.tag === "Include").length;
    const before = await ticked();
    const release = await cases.holdStatus(page);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "running", null, { timeout: 30000 });
    const asked = await logout.press();
    release();
    const arrived = await replyIsThere(page);
    await logout.anyway();
    const after = await ticked();
    return { ok: logout.asks(asked, `${LAST_CHANGES} ${REPLY}`, "Analysis is running.") && arrived && !before && after > 0, detail: { asked, arrived, before, after } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  await testCase("aReplyNotYetAppliedIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await openRe(page);
    await page.locator("#basisChatSendButton").click();
    const arrived = await replyIsThere(page);
    await page.locator("#basisChatCloseButton").click();
    const asked = await logout.press();
    await logout.cancel();
    await page.locator("#basisReviewSurface [data-revise-section]").first().click();
    const kept = await replyIsThere(page);
    return { ok: arrived && logout.asks(asked, REPLY) && kept && !logout.posts, detail: { arrived, asked, kept } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  // Escape answers the question, not the chat behind it.
  await testCase("anUnsentReMessageIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await openRe(page);
    const asked = await logout.press();
    await page.keyboard.press("Escape");
    const after = await page.evaluate(() => ({ question: !elements.resetDraftConfirmModal.hidden, chat: !elements.basisChatOverlay.hidden, typed: elements.basisChatPrompt.value }));
    return { ok: logout.asks(asked, "Your Re message is not sent and will be lost.") && !after.question && after.chat && after.typed === "should be red", detail: { asked, after } };
  });
}

async function otherTabs() {
  await testCase("anotherTabsUnsentChangeIsAsked", async (page) => {
    await savedQuoteReady(page);
    const tab = await otherTab(page);
    const logout = new LogoutPage(tab);
    const quiet = await tab.evaluate(() => (typeof recoveryRecordIsUnsaved === "function" ? browserTabRecovery.otherTabHolds(recoveryRecordIsUnsaved) : "not asked"));
    await page.route(SAVES, onlyPosts(json(503, { status: "failed", errors: ["Synthetic outage"] })));
    await typeCustomer(page, "Other Tab Synthetic Customer");
    await run.openPanel(page, "images").catch(() => {});
    const asked = await logout.press();
    await logout.cancel();
    const kept = await customer(page);
    await page.unroute(SAVES);
    if (await page.locator("#excelGeneratingCloseButton").isVisible()) await page.locator("#excelGeneratingCloseButton").click();
    await run.openPanel(page, "customer");
    await run.openPanel(page, "images");
    await settled(page);
    const saved = await logout.press();
    return { ok: quiet === false && logout.asks(asked, OTHER_TAB, "Finish or save it in that tab first.") && kept === "Other Tab Synthetic Customer" && saved.signedOut,
      detail: { quiet, asked, kept, saved } };
  });

  await testCase("anotherTabsAnalysisIsAsked", async (page) => {
    await cases.holdStatus(page);
    await cases.start(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    const tab = await otherTab(page);
    const logout = new LogoutPage(tab);
    const asked = await logout.press();
    await logout.anyway();
    return { ok: logout.asks(asked, OTHER_TAB), detail: { asked } };
  });
}

try {
  await run.start({ ...reply(), basis_chat_reply: true });
  await saving();
  await aiWork();
  await otherTabs();
  result.saves = run.saves.totals();
  if (failed.length) throw new Error("logout checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
