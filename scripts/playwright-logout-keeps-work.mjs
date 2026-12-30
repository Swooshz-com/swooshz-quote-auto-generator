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
// A save was sent and never answered.
const LAST_CHANGES_UNKNOWN = "Your last changes to this quote may not be saved and may be lost.";
const ANALYSIS = "The analysis is still running and its answer will be lost.";
const REPLY = "The AI's reply to your Re message will be lost.";
const OTHER_TAB = "Work in another tab is not saved and may be lost.";

const customer = (page) => page.evaluate(() => elements.clientName.value);
const typeCustomer = async (page, name) => {
  await run.openPanel(page, "customer");
  await settled(page);
  await page.locator("#clientNameEditor").fill(name);
};
// The page saves a change by itself and says at once that it could not; staff close that before they press Logout.
const closeNotSaved = async (page) => {
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden && elements.excelGeneratingTitle.textContent === "Quote not saved", null, { timeout: 30000 });
  await page.locator("#excelGeneratingCloseButton").click();
};
const savedQuote = async (id) => (await run.record(id)).draft_state;
const quoteId = (page) => page.evaluate(() => state.quoteSessionId);
const onlyPosts = (handler) => (route) => (route.request().method() === "POST" ? handler(route) : route.fallback());
// A quote with its lines ticked and saved, by the page itself and again with the step staff leave.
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

  // The server refuses the save, which the page has said already: the question says why, Cancel keeps the change, and once it answers Logout saves it.
  await testCase("aSaveTheServerFailsIsAsked", async (page) => {
    const logout = new LogoutPage(page);
    await cases.quoteReady(page);
    const id = await quoteId(page);
    await page.route(SAVES, onlyPosts(json(503, { status: "failed", errors: ["Synthetic outage"] })));
    await typeCustomer(page, "Kept Synthetic Customer");
    await closeNotSaved(page);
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
    return { ok: logout.asks(asked, LAST_CHANGES_UNKNOWN, /^Quote could not be saved\. .+ Code: [A-Z_]+\.$/) && asked.savingShown === "Saving your quote"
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
    await closeNotSaved(page);
    const asked = await logout.press();
    await logout.anyway();
    return { ok: logout.asks(asked, LAST_CHANGES_UNKNOWN) && logout.posts === 1 && !(await logout.leftBehind()).length
      && (await savedQuote(id)).quoteDetails.client.name === before, detail: { asked, left: await logout.leftBehind(), posts: logout.posts } };
  });

  // A digit held down in a line's quantity box gives a number the page cannot store, so it can neither save nor read the
  // quote. Logout asks, Cancel keeps it, and Log out anyway signs out.
  await testCase("logOutAnywayWorksOnAQuoteThePageCannotRead", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    const boxes = page.locator("#basisReviewSurface [data-basis-quantity-edit]");
    const input = page.locator("#basisReviewSurface .basis-quantity-input");
    let typed = false;
    for (let index = 0; !typed && index < await boxes.count(); index += 1) {
      await boxes.nth(index).click();
      // Only a line without a catalogue match takes any whole number.
      typed = await input.evaluate((element) => element.dataset.basisQuantityFree === "1");
      if (typed) await input.fill("9".repeat(20));
      await page.keyboard.press(typed ? "Enter" : "Escape");
    }
    const unreadable = await page.evaluate(() => { try { quoteSessionDraftComparisonKey(); return ""; } catch (error) { return error.message; } });
    const asked = await logout.press();
    await logout.cancel();
    const cancelled = await logout.stays();
    const again = await logout.press();
    const out = await logout.anyway().then(() => true, () => false);
    return { ok: typed && Boolean(unreadable) && logout.asks(asked, LAST_CHANGES, /^Quote could not be saved\. .+ Code: INTERNAL_ERROR\.$/)
      && cancelled.signedIn && !cancelled.posts && logout.asks(again, LAST_CHANGES) && out && logout.posts === 1 && !(await logout.leftBehind()).length,
    detail: { typed, unreadable, asked, cancelled, again, out, posts: logout.posts, asking: await page.evaluate(() => (typeof state === "undefined" ? null : state.isAskingToLogOut)) } };
  });

  // A browser that refuses its storage while Logout looks for other tabs' work, and again while it clears the copies: it
  // still asks, and Log out anyway still ends at "Signed out". The sign-out answer clears the browser by itself.
  await testCase("aFaultInLookingAtTheWorkStillAsks", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    await page.evaluate(() => { 
      browserTabRecovery.window = { sessionStorage: window.sessionStorage, get localStorage() { throw new Error("Synthetic: the browser refuses its storage"); } };
    });
    const asked = await logout.press();
    await logout.cancel().catch(() => {});
    const again = await logout.press();
    const out = await logout.anyway().then(() => true, () => false);
    return { ok: logout.asks(asked, LAST_CHANGES, /Code: INTERNAL_ERROR\.$/) && logout.asks(again, LAST_CHANGES) && out && logout.posts === 1
      && !(await logout.leftBehind()).length, detail: { asked, again, out, posts: logout.posts } };
  });

  // Nothing of the browser's storage can be reached: the server has signed out, so the page leaves all the same.
  await testCase("aBrowserThatRefusesItsStorageStillLogsOut", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    await page.evaluate(() => ["localStorage", "sessionStorage", "indexedDB"].forEach((name) => Object.defineProperty(window, name, { configurable: true,
      get() { throw new Error("Synthetic: the browser refuses its storage"); } })));
    const pressed = await logout.press();
    if (!pressed.signedOut) await logout.anyway();
    return { ok: page.url().endsWith("/signed-out") && logout.posts === 1, detail: { pressed, url: page.url(), posts: logout.posts } };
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
    return { ok: logout.asks(asked, LAST_CHANGES_UNKNOWN, "The connection was interrupted, so this page cannot tell whether your last change was saved. Please try again. Code: CONNECTION_LOST.") && asked.savingShown === "Saving your quote"
      && cancelled.customer === "Slow Synthetic Customer" && cancelled.signedIn && !cancelled.busy && again.loss === LAST_CHANGES_UNKNOWN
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

  // The question named the analysis only. A quote that can no longer be read by then is asked about too, not lost unsaid.
  await testCase("aQuoteUnreadableByThenIsAskedToo", async (page) => {
    const logout = new LogoutPage(page);
    await cases.holdStatus(page);
    await cases.start(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    const asked = await logout.press();
    await page.evaluate(() => { buildSessionSnapshot = () => { throw new TypeError("Synthetic: the quote cannot be read"); }; });
    await page.locator("#confirmResetDraftButton").click();
    const named = await page.waitForFunction((text) => !elements.resetDraftConfirmModal.hidden
      && document.querySelector("#resetDraftConfirmText strong").textContent === text, `${LAST_CHANGES} ${ANALYSIS}`, { timeout: 10000 }).then(() => true, () => false);
    const out = await logout.anyway().then(() => true, () => false);
    return { ok: logout.asks(asked, ANALYSIS) && named && out, detail: { asked, named, out } };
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

  const openRe = async (page) => {
    await savedQuoteReady(page);
    await openReHere(page);
  };
  const openReHere = async (page) => {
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

  // A tick saved as a single line is on the server, so a Re message sent after it leaves only its answer to lose.
  await testCase("aTickAlreadySavedIsNotCalledUnsaved", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    const id = await quoteId(page);
    const lineSaves = [];
    page.on("response", (response) => { if (new URL(response.url()).pathname === "/api/quote-sessions/line-decisions") lineSaves.push(response.status()); });
    const target = await page.evaluate(() => state.quoteBasisSections.flatMap((section) => section.lines).find((row) => row.tag === "Include").id);
    // Until Confirm the server holds a line ticked back in as excluded, with the mark that asks for its price again.
    const onServer = async () => {
      const draft = await savedQuote(id);
      return { tag: draft.quoteBasisSections.flatMap((section) => section.lines).find((row) => row.id === target).tag,
        backIn: Boolean(draft.lineItems.find((row) => row.source_basis_line_id === target)?.reincluded_catalog_selection) };
    };
    await run.tag(page, target, "Exclude");
    await run.openPanel(page, "customer");
    await settled(page);
    await run.openPanel(page, "basis");
    const excluded = await onServer();
    await run.tag(page, target, "Include");
    await settled(page);
    const ticked = await onServer();
    const quiet = await page.evaluate(() => (typeof logout === "undefined" ? null : !logout.quoteIsUnsent()));
    await openReHere(page);
    const release = await cases.holdStatus(page);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "running", null, { timeout: 30000 });
    const asked = await logout.press();
    await logout.cancel();
    release();
    const arrived = await replyIsThere(page);
    return { ok: excluded.tag === "Exclude" && !excluded.backIn && ticked.backIn && lineSaves.join() === "200" && quiet && logout.asks(asked, REPLY) && !asked.reason && arrived,
    detail: { excluded, ticked, lineSaves, quiet, asked, arrived } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  // The page saves nothing while it waits for the AI. An X whose save had not gone yet when the Re message was sent waits;
  // once the reply is there, Log out anyway saves it first.
  await testCase("aChangeThatHadToWaitIsSaved", async (page) => {
    const logout = new LogoutPage(page);
    await savedQuoteReady(page);
    const id = await quoteId(page);
    const target = await page.evaluate(() => state.quoteBasisSections.flatMap((section) => section.lines).filter((row) => row.tag === "Include").at(-1).id);
    const tag = async () => (await savedQuote(id)).quoteBasisSections.flatMap((section) => section.lines).find((row) => row.id === target).tag;
    // As after many saves in a minute, but long enough for a slow computer to send the Re message first.
    await page.evaluate(() => { QuoteSavePace.SPACING_MS = 60000; while (!quoteSavePace.waitMs()) quoteSavePace.sent(); });
    await run.tag(page, target, "Exclude");
    await openReHere(page);
    const release = await cases.holdStatus(page);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "running", null, { timeout: 30000 });
    const before = await tag();
    const asked = await logout.press();
    release();
    const arrived = await replyIsThere(page);
    await logout.anyway();
    const after = await tag();
    return { ok: logout.asks(asked, `${LAST_CHANGES} ${REPLY}`, "Analysis is running.") && arrived && before === "Include" && after === "Exclude", detail: { asked, arrived, before, after } };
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
    const quiet = await tab.evaluate(() => (typeof recoveryRecordIsUnsaved === "function" ? browserTabRecovery.otherTabCopies(recoveryRecordIsUnsaved).length > 0 : "not asked"));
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
    return { ok: quiet === false && logout.asks(asked, OTHER_TAB, "Finish or save it in that tab first. If that tab is closed, press Modify quote on its quote in the Dashboard.") && kept === "Other Tab Synthetic Customer" && saved.signedOut,
      detail: { quiet, asked, kept, saved } };
  });

  // Row 39. Behind "Workspace unavailable" the page has not opened its own copy, and no key acts on Logout (#443 row 25),
  // but voice control and screen readers still press it.
  await testCase("thisTabsUnopenedCopyIsAsked", async (page) => {
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageInput").setInputFiles({ name: "new-render.png", mimeType: "image/png", buffer: await run.png(page, 640, 480) });
    await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
    await page.route("**/api/profiles", json(503, { status: "failed", errors: ["Synthetic outage"] }));
    await page.reload();
    await page.waitForFunction(() => typeof elements !== "undefined" && elements.dashboardLoadingTitle.textContent === "Workspace unavailable", null, { timeout: 30000 });
    await page.locator("#topbarLogoutLink").evaluate((link) => link.click());
    const asked = await page.waitForFunction(() => !elements.resetDraftConfirmModal.hidden, null, { timeout: 15000 })
      .then(() => page.evaluate(() => document.querySelector("#resetDraftConfirmText strong").textContent), () => "");
    if (!asked) return { ok: false, detail: { asked, url: page.url() } };
    // The question is over the page's own message, so staff can answer it.
    await page.locator("#cancelResetDraftButton").click({ timeout: 5000 });
    await page.unroute("**/api/profiles");
    await page.reload();
    await LogoutPage.booted(page);
    const kept = await page.evaluate(() => ({ view: state.activeAppView, files: state.images.filter((image) => referenceFileHasPayload(image)).length }));
    return { ok: asked === LAST_CHANGES && kept.view === "quote" && kept.files === 1, detail: { asked, kept } };
  }, { expectedStarts: 0 });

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
