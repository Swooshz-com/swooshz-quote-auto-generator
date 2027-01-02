// Signing out in one window while another window of the same browser is open (#209 rows 35 to 38, 42, 43, 68, 82, 83, 89 to 92,
// 114, 117 to 120). The other window goes to the Signed out page by itself, keeps what was changed there for the same person's next
// sign-in, a new picture and a running analysis included, and drops all of it, from the screen too, once another person signs
// in, whose own work it leaves alone. A window that misses the sign-out reaches the sign-in form at its next request. Logout itself always
// ends or says why not.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
// The argument is one part (everyWindow, goesOnAgain, asksAgain, leftAlone, samePerson, anotherPerson or freshTab), or a piece of a check's name to
// run by hand. freshTab keeps its quotes in a database, where each person has their own, so only its own name runs it.
import fs from "node:fs/promises";
import path from "node:path";
import { signIn } from "./internal-password-browser-test.mjs";
import { AnalysisCases, basisArrived, json, outcome, proxyPage, reply, settled } from "./lib/analysis-cases.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("signed-out-elsewhere");
const only = process.argv[2] || "";
const parts = { everyWindow, goesOnAgain, asksAgain, leftAlone, samePerson, anotherPerson, freshTab };
const cases = new AnalysisCases(run, Object.hasOwn(parts, only) ? "" : only);
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const SAVES = "**/api/quote-sessions";
const ANOTHER_PERSON = ["alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password"];
const CHANGED = "Changed Synthetic Customer";
const SECOND_REFERENCE = "Synthetic Second Pricing";

const onlyPosts = (handler) => (route) => (route.request().method() === "POST" ? handler(route) : route.fallback());
const quoteId = (page) => page.evaluate(() => state.quoteSessionId);
const customer = (page) => page.evaluate(() => (typeof elements === "undefined" ? "" : elements.clientName.value));
const savedCustomer = async (id) => (await run.record(id)).draft_state.quoteDetails.client.name;
const typeCustomer = (page, name) => page.locator("#clientNameEditor").fill(name);
// Where the window ends up by itself: the sign-in form, the Signed out page, or what it says instead.
const ENDS = { "/login": "sign-in form", "/signed-out": "Signed out page" };
const reachesSignIn = (page) => page.waitForURL((url) => url.pathname in ENDS, { timeout: 20000 }).then(() => ENDS[new URL(page.url()).pathname],
  () => page.evaluate(() => document.querySelector("#stepMessagePopup")?.innerText.trim() || location.pathname));
// Signs out in the other window, past its question when it has one.
const signOutIn = async (other, logout = new LogoutPage(other)) => {
  const pressed = await logout.press();
  if (!pressed.signedOut) await logout.anyway();
  return pressed;
};
const signInAt = async (page, ...person) => {
  await signIn(page, run.server.baseUrl, ...person);
  await LogoutPage.booted(page);
};
// The window does not hear what the others of this browser say: its browser cannot tell it, or had put it to sleep.
const hearsNothing = (page, ...what) => page.evaluate((names) => names.forEach((name) => { browserTabRecovery[name] = () => {}; }),
  what.length ? what : ["onSignOut", "onSignIn"]);
const missesTheSignOut = (page) => hearsNothing(page, "onSignOut");
// The server's answer to a save, as if it were down: what is typed stays unsaved.
const savesFail = (page) => page.route(SAVES, onlyPosts(json(503, { status: "failed", errors: ["Synthetic outage"] })));
const halfTypeName = async (page) => {
  await run.openPanel(page, "quote_company");
  await page.locator("#savePresetButton").click();
  await page.locator("#profileNameInput").fill("Synthetic booth prof");
};
const halfTypeReMessage = async (page, words) => {
  await run.openPanel(page, "basis");
  await page.locator("#basisReviewSurface [data-revise-section]").first().click();
  await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#basisChatPrompt").fill(words);
};
// The browser refuses this page its storage, whatever asks.
const refusesStorage = (page, ...names) => page.evaluate((all) => all.forEach((name) => Object.defineProperty(window, name, { configurable: true,
  get() { throw new Error("Synthetic: the browser refuses its storage"); } })), names);
const popup = (page) => page.waitForFunction(() => document.querySelector("#stepMessagePopup")?.hidden === false, null, { timeout: 20000 })
  .then(() => page.evaluate(() => document.querySelector("#stepMessagePopup").innerText.replace(/\s+/g, " ").trim()), () => "");
// The window's next questions who is signed in get these answers in place of the server's. Returns when each one was asked.
const cutOff = (route) => route.abort("connectionreset");
const nextSessionAnswers = async (page, ...answers) => {
  const asked = [];
  await page.route("**/api/session", (route) => { asked.push(Date.now()); return (answers.shift() || ((each) => each.fallback()))(route); });
  return asked;
};
// Types a customer, or what this box holds, which the server refuses to save, and closes the page's word on that.
const typeUnsaved = async (page, words, box = "#clientNameEditor") => {
  await savesFail(page);
  await page.locator(box).fill(words);
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 30000 });
  await page.locator("#excelGeneratingCloseButton").click();
};
// The window's own waits between its questions, this many times shorter.
const asksSooner = (page, times = 10) => page.evaluate((by) => { SignInElsewhere.ASK_AGAIN_MS = SignInElsewhere.ASK_AGAIN_MS.map((ms) => ms / by); }, times);
// The browser has no room for the window's copy of its quote, until window.roomAgain().
const noRoomForTheCopy = (page) => page.evaluate(() => {
  const { setItem } = Storage.prototype;
  window.roomAgain = () => { Storage.prototype.setItem = setItem; };
  Storage.prototype.setItem = function (key, value) {
    if (key.startsWith(QUOTE_SESSION_STORAGE_KEY)) throw new DOMException("Synthetic: no room", "QuotaExceededError");
    return setItem.call(this, key, value);
  };
});
// Presses Logout in this window; the server has signed out (or answers so, as given), and the window hears it only once answer() is called.
const logoutUnderWay = async (other, reply = (route, response) => route.fulfill({ response })) => {
  let answer = null;
  const revoked = new Promise((resolve) => {
    other.route("**/logout", async (route) => {
      const response = reply.length > 1 ? await route.fetch() : null;
      const held = new Promise((done) => { answer = done; });
      resolve();
      await held;
      await reply(route, response).catch(() => {});
    });
  });
  await other.locator("#topbarLogoutLink").click();
  await revoked;
  return () => answer();
};
// A saved quote open on Customer in the first window, and a second window on the Dashboard.
const twoWindows = async (page) => {
  await cases.finishedQuote(page);
  return { id: await quoteId(page), other: await LogoutPage.otherWindow(run, page) };
};
// A running first analysis in the first window, its answer held back, and a second window on the Dashboard.
const analysisAndWindow = async (page) => {
  const release = await cases.holdStatus(page);
  await cases.start(page);
  await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  return { release, id: await quoteId(page), other: await LogoutPage.otherWindow(run, page) };
};
// What of the first person's work a window still shows, and what this browser still stores of it.
const traces = (page, { text, id }) => page.evaluate(async ({ text, id }) => {
  const stored = Object.keys(localStorage).filter((key) => [text, id].some((part) => part && localStorage.getItem(key).includes(part)));
  const files = await new Promise((resolve, reject) => {
    const opening = indexedDB.open(QUOTE_SESSION_FILE_DB_NAME);
    opening.onerror = () => reject(opening.error);
    // No store yet: this browser holds no file, and the app makes the store itself.
    opening.onupgradeneeded = () => { opening.transaction.abort(); resolve(0); };
    opening.onsuccess = () => {
      const db = opening.result;
      const count = db.transaction(QUOTE_SESSION_FILE_STORE_NAME).objectStore(QUOTE_SESSION_FILE_STORE_NAME).count();
      count.onsuccess = () => { db.close(); resolve(count.result); };
    };
  });
  return { view: state.activeAppView, quote: state.quoteSessionId || "", job: state.activeJob?.id || "",
    shown: Boolean(text) && (document.body.innerText.includes(text) || elements.clientName.value === text), stored, files };
}, { text, id });
const nothing = (seen) => seen.view === "dashboard" && !seen.quote && !seen.job && !seen.shown && !seen.stored.length && !seen.files;
// The window leaves the first person's quote without anyone touching it.
const leavesByItself = (page, id) => page.waitForFunction((quote) => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && state.quoteSessionId !== quote,
  id, { timeout: 15000 }).then(() => true, () => false);

// How a window goes: closed, or put in the background.
const leave = {
  closed: async (page) => {
    const closed = page.waitForEvent("close", { timeout: 15000 });
    await page.close({ runBeforeUnload: true });
    await closed;
  },
  hidden: async (page) => {
    await page.evaluate(() => {
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.waitForTimeout(500);
  },
};

async function everyWindow() {
  // Row 36. Nobody touches the other windows: the quote leaves the screen, one with nothing unsaved stores nothing, and none
  // opens a sign-in form, of which a browser can use only the last and an office address ten a minute. The one that staff
  // then open works at the first try.
  await testCase("theOtherWindowsGoToTheSignedOutPageByThemselves", async (page) => {
    const { other } = await twoWindows(page);
    const third = await LogoutPage.otherWindow(run, page);
    const forms = [];
    page.context().on("request", (request) => { if (request.method() === "GET" && new URL(request.url()).pathname === "/login") forms.push(request.url()); });
    const logout = new LogoutPage(other);
    const pressed = await signOutIn(other, logout);
    const ends = [await reachesSignIn(page), await reachesSignIn(third)];
    await page.waitForTimeout(1000);
    const formsBefore = forms.length;
    const kept = (await logout.leftBehind()).filter((name) => !name.startsWith("swooshz_tab_seen"));
    await page.getByRole("link", { name: "Sign in again", exact: true }).click();
    await page.getByLabel("Email", { exact: true }).fill("alpha-admin" + "@" + "example.test");
    await page.getByLabel("Password", { exact: true }).fill("synthetic-browser-admin-password");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    const opens = await page.waitForURL(run.server.baseUrl + "/", { timeout: 15000 }).then(() => true, () => false);
    return { ok: pressed.signedOut && ends.every((end) => end === "Signed out page") && !formsBefore && !kept.length && opens && forms.length === 1,
      detail: { pressed, ends, formsBefore, kept, opens, forms: forms.length } };
  });

  await testCase("anUnsavedChangeWaitsForTheSamePerson", async (page) => {
    const { id, other } = await twoWindows(page);
    await typeUnsaved(page, CHANGED);
    const pressed = await signOutIn(other);
    const ends = await reachesSignIn(page);
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: Boolean(pressed.loss) && ends === "Signed out page" && saved === CHANGED, detail: { pressed, ends, saved } };
  });

  // The owner's rule: what is half typed is not taken away. The window is left as it is, and what was typed can be used once
  // the same person is signed in again.
  const leftAlone = async (page, box) => {
    await page.waitForTimeout(2000);
    return page.evaluate((id) => ({ path: location.pathname, typed: document.querySelector(id).value,
      popup: document.querySelector("#stepMessagePopup").hidden ? "" : document.querySelector("#stepMessagePopup").innerText }), box);
  };
  await testCase("aWindowWithAHalfTypedReMessageStaysOpen", async (page, starts) => {
    const { other } = await twoWindows(page);
    await halfTypeReMessage(page, "should be red");
    await signOutIn(other);
    const stays = await leftAlone(page, "#basisChatPrompt");
    await signInAt(other);
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "sqm synthetic carpet tile - red", tag: null, quantity: null, unit: null }));
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => !elements.basisChatProposalActions.hidden && !elements.basisChatApplyButton.disabled
      || state.basisChat.completionNotice, null, { timeout: 60000 }).catch(() => {});
    const sent = await page.evaluate(() => ({ chat: elements.basisChatMessages.innerText, notice: state.basisChat.completionNotice?.kind || "", applies: !elements.basisChatApplyButton.disabled }));
    return { ok: stays.path === "/" && stays.typed === "should be red" && !stays.popup && sent.chat.includes("should be red") && !sent.notice && sent.applies
      && new Set(starts).size === 2, detail: { stays, sent } };
    // The message's one job is sent twice: with the token of before, and with the new one.
  }, { expectedStarts: 3, expectedCalls: 1 });

  await testCase("aWindowWithAHalfTypedProfileNameStaysOpen", async (page) => {
    const { other } = await twoWindows(page);
    await halfTypeName(page);
    await signOutIn(other);
    const stays = await leftAlone(page, "#profileNameInput");
    const marked = () => page.evaluate(() => state.signedOutElsewhere);
    const marks = [await marked()];
    await signInAt(other);
    // Heard that the same person is signed in again: a sign-in that ends by itself later goes to the sign-in form.
    marks.push(await marked());
    // This server saves no profiles; the name goes to it under the new sign-in.
    const sent = [];
    page.on("request", (request) => { if (request.url().endsWith("/api/settings/profiles")) sent.push([request.headers()["x-swooshz-csrf"] || "", request.postDataJSON()?.label]); });
    const answered = page.waitForFunction(() => state.profileNameError && !state.profileSaveBusy, null, { timeout: 20000 }).then(() => true, () => false);
    await page.locator("#confirmProfileNameButton").click();
    const [token, name] = await answered ? sent.at(-1) || [] : [];
    const renewed = Boolean(token) && token === await other.evaluate(() => state.csrfToken);
    return { ok: stays.path === "/" && stays.typed === "Synthetic booth prof" && !stays.popup && renewed && name === "Synthetic booth prof"
      && marks.join() === "true,false", detail: { stays, marks, renewed, name, requests: sent.length } };
  });

  // The first window wakes up after the same person signed in again and hears the old sign-out: it goes on where it was, with
  // an Output cell open for typing. When that later sign-in ends by itself, it goes to the sign-in form as ever.
  await testCase("aSignOutHeardLateLeavesTheWindowAsItIs", async (page) => {
    const { other } = await twoWindows(page);
    await run.openPanel(page, "output");
    await settled(page);
    await page.evaluate(() => {
      const hear = browserTabRecovery.onSignOut;
      const late = [];
      browserTabRecovery.onSignOut = (scope) => late.push(scope);
      window.wakeUp = () => { late.forEach(hear); return late.length; };
    });
    await signOutIn(other);
    await signInAt(other);
    let loads = 0;
    page.on("framenavigated", () => { loads += 1; });
    await page.locator('#pricingMatchesBody [data-output-edit-field="unit_price_override"]').first().dblclick();
    await page.locator('#pricingMatchesBody [data-output-editor-field="unit_price_override"]').fill("77");
    const typing = () => page.evaluate(() => ({ typed: document.querySelector("#pricingMatchesBody [data-output-editor-field]")?.value, focus: document.activeElement?.dataset.outputEditorField,
      stored: Object.keys(localStorage).filter((key) => key.endsWith(browserTabRecovery.id)).sort().join(), popup: document.querySelector("#stepMessagePopup").hidden }));
    const before = await typing();
    const heard = await page.evaluate(() => window.wakeUp());
    await page.waitForTimeout(1500);
    const after = await typing();
    const undisturbed = heard === 1 && !loads && before.typed === "77" && JSON.stringify(after) === JSON.stringify(before);
    await page.keyboard.press("Escape");
    await page.context().clearCookies();
    await page.locator("#backToDashboardButton").click();
    const ends = await reachesSignIn(page);
    return { ok: undisturbed && ends === "sign-in form", detail: { heard, loads, before, after, ends } };
  });

  // Row 37. Signing in again in the second window, without signing out, changes the sign-in under the first one.
  await testCase("logoutWorksAfterSigningInAgainElsewhere", async (page) => {
    const { other } = await twoWindows(page);
    await signInAt(other);
    const logout = new LogoutPage(page);
    const pressed = await logout.press();
    return { ok: pressed.signedOut && logout.posts === 2, detail: { pressed, posts: logout.posts } };
  });

  // The new token is taken once: a server that goes on refusing is asked twice, and the page says so.
  await testCase("aLogoutRefusedAgainIsSaid", async (page) => {
    const logout = new LogoutPage(page);
    await page.route("**/logout", json(403, { status: "blocked", errors: ["Synthetic refusal"], error_code: "CSRF_INVALID" }));
    await page.locator("#topbarLogoutLink").click();
    const said = await popup(page);
    await page.waitForTimeout(500);
    return { ok: /You are still signed in\. Please try Logout again\. .*Code: CSRF_INVALID\.$/.test(said) && logout.posts === 2, detail: { said, posts: logout.posts } };
  }, { expectedStarts: 0 });

  // Row 43. The server never answers: the page says so instead of waiting for good, and Logout can be pressed again.
  await testCase("aLogoutTheServerNeverAnswersIsSaid", async (page) => {
    const logout = new LogoutPage(page);
    await page.evaluate(() => { Object.assign(Logout, { ANSWER_LIMIT_MS: 1500, SESSION_LIMIT_MS: 1500 }); });
    const said = {};
    await page.route("**/logout", () => {});
    await page.locator("#topbarLogoutLink").click();
    said.stillIn = await popup(page);
    if (!said.stillIn) return { ok: false, detail: { said } };
    await page.locator("#stepMessagePopupClose").click();
    // Now the server does not say either whether staff are still signed in.
    await page.route("**/api/session", () => {});
    await page.locator("#topbarLogoutLink").click();
    said.unknown = await popup(page);
    if (said.unknown) await page.locator("#stepMessagePopupClose").click();
    await page.unroute("**/api/session");
    await page.unroute("**/logout");
    // The server signs out, and only its answer is lost.
    await page.route("**/logout", async (route) => { await route.fetch(); });
    const pressed = await logout.press();
    return { ok: /You are still signed in\. Please try Logout again\. Code: CONNECTION_LOST\.$/.test(said.stillIn)
      && /You may still be signed in\. Please try Logout again\. Code: CONNECTION_LOST\.$/.test(said.unknown) && pressed.signedOut,
    detail: { said, pressed } };
  }, { expectedStarts: 0 });

  // The server says at Logout that the sign-in has already ended: that is enough, whatever becomes of a second question.
  await testCase("aLogoutOfAnEndedSignInAsksNothingMore", async (page) => {
    const logout = new LogoutPage(page);
    let asked = 0;
    await LogoutPage.booted(page);
    await page.context().clearCookies();
    await page.route("**/api/session", (route) => { asked += 1; return route.abort(); });
    const pressed = await logout.press();
    return { ok: pressed.signedOut && !asked, detail: { pressed, asked } };
  }, { expectedStarts: 0 });

  // The earlier build's files are read late, name another person, and the browser refuses its storage by then.
  await testCase("aLateClearingWithoutStorageFailsQuietly", async (page) => {
    await LogoutPage.booted(page);
    const faults = [];
    page.on("pageerror", (error) => faults.push(String(error.stack || error).slice(0, 600)));
    const answer = await page.evaluate(async () => {
      let found = null;
      const { soon } = earlierSessionFiles;
      earlierSessionFiles.sweep = () => new Promise((resolve) => { found = resolve; });
      earlierSessionFiles.soon = async () => { earlierSessionFiles.soon = soon; return null; };
      const { otherScope } = await settleEarlierSessionFiles(currentBrowserRecoveryScope());
      window.findLate = () => found(true);
      return otherScope;
    });
    await refusesStorage(page, "localStorage", "sessionStorage", "indexedDB");
    await page.evaluate(() => window.findLate());
    await page.waitForTimeout(1000);
    const view = await page.evaluate(() => state.activeAppView);
    return { ok: answer === false && !faults.length && view === "dashboard", detail: { answer, faults, view } };
  }, { expectedStarts: 0 });

  // Another window holds the browser's file store, as with a large write: Logout does not wait for it for good.
  await testCase("aFileStoreAnotherWindowHoldsDoesNotStopLogout", async (page) => {
    const other = await LogoutPage.otherWindow(run, page);
    await other.evaluate(async () => {
      const db = await openSessionFileDb();
      const store = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readwrite").objectStore(QUOTE_SESSION_FILE_STORE_NAME);
      const hold = () => { store.count().onsuccess = hold; };
      hold();
    });
    // The session already ended, so no answer of the server clears the browser and closes the other window's store.
    await page.context().clearCookies();
    const pressed = await new LogoutPage(page).press();
    return { ok: pressed.signedOut, detail: { pressed } };
  }, { expectedStarts: 0 });

  // Row 38. The other window's sign-out takes longer than this one waits: the change is not stored to be cleared with it.
  // This window says that it is still needed, and keeps the change once the sign-out is through.
  await testCase("aVerySlowSignOutNeverTakesTheChange", async (page) => {
    const { id, other } = await twoWindows(page);
    // A window waits longer than the longest sign-out: one answer, two questions and the clearing.
    const waitsLonger = await page.evaluate(() => (typeof CLEAR_STORED_WORK_LIMIT_MS === "number"
      && Logout.ELSEWHERE_LIMIT_MS > Logout.ANSWER_LIMIT_MS + 2 * Logout.SESSION_LIMIT_MS + CLEAR_STORED_WORK_LIMIT_MS));
    await page.evaluate(() => { Logout.ELSEWHERE_LIMIT_MS = 2000; });
    const answer = await logoutUnderWay(other);
    await typeCustomer(page, CHANGED);
    const said = await popup(page);
    answer();
    await other.waitForURL("**/signed-out", { timeout: 20000 });
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: waitsLonger && said.includes("Sign in is required. Keep this page open") && ends === "Signed out page" && saved === CHANGED, detail: { waitsLonger, said, ends, saved } };
  });

  // Row 82. The question who is signed in gets no answer of the app's: it is asked again, each time after a longer wait, a
  // tenth of the real one here.
  await testCase("aWindowAsksAgainUntilItHasAnAnswer", async (page) => {
    const { other } = await twoWindows(page);
    const waits = await page.evaluate(() => {
      if (typeof SignInElsewhere === "undefined") return [];
      const real = SignInElsewhere.ASK_AGAIN_MS;
      SignInElsewhere.ASK_AGAIN_MS = real.map((ms) => ms / 10);
      return real;
    });
    const asked = await nextSessionAnswers(page, cutOff, proxyPage(502), proxyPage(200), cutOff, cutOff);
    await signOutIn(other);
    const ends = await reachesSignIn(page);
    const gaps = asked.slice(1).map((at, index) => at - asked[index]);
    const grows = waits.join() === "3000,6000,12000,30000" && [...waits, waits.at(-1)].every((ms, index) => gaps[index] >= ms / 10);
    return { ok: ends === "Signed out page" && asked.length === 6 && grows, detail: { ends, waits, gaps } };
  });

  // Row 91. A file of a new quote that no server holds is still being read at the sign-out: the window stays and asks
  // nothing until it is read, then leaves by itself.
  await testCase("aNewQuoteLeavesOnceItsFileIsRead", async (page) => {
    const other = await LogoutPage.otherWindow(run, page);
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await page.evaluate(() => {
      const { readAsDataURL } = FileReader.prototype;
      const { arrayBuffer } = Blob.prototype;
      const gate = new Promise((resolve) => { window.finishReading = resolve; });
      FileReader.prototype.readAsDataURL = function (...args) { gate.then(() => readAsDataURL.apply(this, args)); };
      Blob.prototype.arrayBuffer = async function () { await gate; return arrayBuffer.call(this); };
    });
    await page.locator("#imageInput").setInputFiles({ name: "new.png", mimeType: "image/png", buffer: await run.png(page, 320, 200) });
    await page.waitForFunction(() => state.browserRecoveryFileOperations > 0, null, { timeout: 15000 });
    const asked = await nextSessionAnswers(page);
    await signOutIn(other);
    await page.waitForTimeout(4000);
    const reading = { path: new URL(page.url()).pathname, asked: asked.length };
    await page.evaluate(() => window.finishReading());
    const ends = await reachesSignIn(page);
    return { ok: reading.path === "/" && !reading.asked && ends === "Signed out page", detail: { reading, ends } };
  }, { expectedStarts: 0 });

  // Row 83. Only the app's own answer to Logout signs out: a good answer of a proxy or a Wi-Fi page is a failed Logout.
  await testCase("aForeignAnswerToLogoutDoesNotSignOut", async (page) => {
    const logout = new LogoutPage(page);
    const seen = [];
    for (const answer of [proxyPage(200), (route) => route.fulfill({ status: 204 })]) {
      await page.route("**/logout", answer);
      await page.locator("#topbarLogoutLink").click();
      seen.push({ said: await popup(page), path: new URL(page.url()).pathname });
      await page.unroute("**/logout");
      if (seen.at(-1).path !== "/") return { ok: false, detail: { seen } };
      await page.locator("#stepMessagePopupClose").click();
    }
    const pressed = await logout.press();
    return { ok: seen.every(({ said, path }) => said.includes("You are still signed in. Please try Logout again.") && path === "/") && pressed.signedOut, detail: { seen, pressed } };
  }, { expectedStarts: 0 });
}

// Staff pressed Save, or the window asked the server something, while nobody was signed in: it was refused, and the window
// says so. Once the same person is signed in again it says so no more and sends again.
const refusedOnce = (page) => page.waitForFunction(() => state.authenticationRecoveryRequested && !authenticationRecoveryPromise, null, { timeout: 20000 });
const goesOn = (page) => page.waitForFunction(() => !state.authenticationRecoveryRequested && state.authenticated, null, { timeout: 15000 }).then(() => true, () => false);
const said = (page) => page.evaluate(() => (document.querySelector("#stepMessagePopup").hidden ? "" : document.querySelector("#stepMessagePopup").innerText));
// The window's questions who is signed in are answered by the server at once and reach the window only when released.
const holdSession = async (page) => {
  await page.evaluate(() => { Logout.SESSION_LIMIT_MS = 60000; });
  let release;
  let held = 0;
  const released = new Promise((resolve) => { release = resolve; });
  await page.route("**/api/session", async (route) => {
    const response = await route.fetch();
    held += 1;
    await released;
    await route.fulfill({ response }).catch(() => {});
  });
  const answered = async (count = 1) => { for (const until = Date.now() + 20000; held < count && Date.now() < until;) await page.waitForTimeout(50); };
  return { answered, release };
};

// The same person signs in again in the other window: a window that stayed open goes on where it was.
async function goesOnAgain() {
  await testCase("aHalfTypedReMessageGoesOutAfterARefusedRequest", async (page) => {
    const { other } = await twoWindows(page);
    await halfTypeReMessage(page, "should be red");
    await signOutIn(other);
    await page.evaluate(() => { void getJson("/api/quote-sessions"); });
    await refusedOnce(page);
    const refused = await said(page);
    // Pressed too early, the message is not sent; staff type it again.
    await page.locator("#basisChatPrompt").press("Enter");
    await page.waitForFunction(() => state.basisChat.completionNotice, null, { timeout: 15000 });
    await page.locator("#basisChatPrompt").fill("should be red");
    await signInAt(other);
    const on = await goesOn(page);
    const after = { said: await said(page), typed: await page.locator("#basisChatPrompt").inputValue(), who: await page.locator("#topbarAuthText").innerText() };
    if (after.said) await page.locator("#stepMessagePopupClose").click();
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "sqm synthetic carpet tile - red", tag: null, quantity: null, unit: null }));
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => !elements.basisChatProposalActions.hidden && !elements.basisChatApplyButton.disabled
      || state.basisChat.completionNotice, null, { timeout: 60000 }).catch(() => {});
    const sent = await page.evaluate(() => ({ notice: state.basisChat.completionNotice?.kind || "", applies: !elements.basisChatApplyButton.disabled }));
    return { ok: refused.includes("Sign in is required. Keep this page open") && on && !after.said && after.typed === "should be red" && after.who.startsWith("Signed in as ")
      && !sent.notice && sent.applies, detail: { refused, on, after, sent } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  // Row 118. Sent while nobody is signed in, the message goes back into its box, which holds the window: it neither leaves nor
  // loses the words, and Send works once the same person is signed in again.
  await testCase("aReMessageSentWhileSignedOutGoesBackIntoItsBox", async (page) => {
    const { other } = await twoWindows(page);
    await halfTypeReMessage(page, "should be red");
    await signOutIn(other);
    await page.evaluate(() => { void getJson("/api/quote-sessions"); });
    await refusedOnce(page);
    if (await said(page)) await page.locator("#stepMessagePopupClose").click();
    await page.locator("#basisChatPrompt").press("Enter");
    await page.waitForFunction(() => state.basisChat.completionNotice, null, { timeout: 15000 });
    // Longer than the window took to leave.
    await page.waitForTimeout(8500);
    const words = () => page.locator("#basisChatPrompt").inputValue({ timeout: 2000 }).catch(() => "no box");
    const stays = { path: new URL(page.url()).pathname, words: await words() };
    if (stays.path !== "/") return { ok: false, detail: { stays } };
    await signInAt(other);
    const on = await goesOn(page);
    if (await said(page)) await page.locator("#stepMessagePopupClose").click();
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "sqm synthetic carpet tile - red", tag: null, quantity: null, unit: null }));
    await page.locator("#basisChatSendButton").click();
    const applies = await page.waitForFunction(() => !elements.basisChatProposalActions.hidden && !elements.basisChatApplyButton.disabled, null, { timeout: 60000 }).then(() => true, () => false);
    return { ok: stays.words === "should be red" && on && applies && await words() === "", detail: { stays, on, applies, words: await words() } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  // When Send itself finds the sign-in ended and nothing else is half done, the window goes, and the message is in the chat
  // after the next sign-in.
  await testCase("aReMessageThatMeetsTheEndedSignInIsInTheChatAfterwards", async (page) => {
    const { other } = await twoWindows(page);
    await missesTheSignOut(page);
    await halfTypeReMessage(page, "should be red");
    await signOutIn(other);
    await page.locator("#basisChatPrompt").press("Enter");
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    const chat = await page.locator("#basisChatMessages").innerText();
    return { ok: ends !== "/" && /should be red[^]*Send it again/.test(chat), detail: { ends, chat } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  await testCase("unsavedPricingEditsGoOutAfterARefusedSave", async (page) => {
    await cases.quoteReady(page);
    const other = await LogoutPage.otherWindow(run, page);
    await page.locator("#settingsButton").click();
    await page.waitForFunction(() => state.editingPricingReferenceId && state.pendingPricingReference?.items?.length && !pricingReferenceOperationBusy(), null, { timeout: 30000 });
    await page.locator("[data-pricing-reference-table-open]").first().click();
    await page.locator('#pricingReferenceTableBody tr[data-preview-row] [data-preview-field="description"]').first().fill("Synthetic changed carpet");
    await page.locator("#pricingReferenceTableOverlay .primary-button[data-pricing-reference-table-close]").click();
    // This server saves no pricing references; what counts is that the edit goes to it under the new sign-in.
    const sent = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().includes("/api/settings/pricing-references")) sent.push([request.headers()["x-swooshz-csrf"] || "", (request.postData() || "").includes("Synthetic changed carpet")]);
    });
    const save = async () => {
      await page.locator("#pricingReferenceSaveButton").click();
      await page.waitForFunction(() => !pricingReferenceOperationBusy(), null, { timeout: 40000 });
    };
    await signOutIn(other);
    await save();
    await refusedOnce(page);
    const before = sent.length;
    await signInAt(other);
    const on = await goesOn(page);
    if (await said(page)) await page.locator("#stepMessagePopupClose").click();
    await save();
    const [token, whole] = sent.slice(before).at(-1) || [];
    const renewed = Boolean(token) && token === await other.evaluate(() => state.csrfToken);
    return { ok: on && renewed && whole, detail: { on, renewed, whole, before, sent: sent.length } };
  });

  // Going on under the new sign-in closes no Output cell staff are typing in, and saves what was changed while signed out.
  await testCase("anOpenCellStaysOpenWhenTheWindowGoesOn", async (page) => {
    const { id, other } = await twoWindows(page);
    await run.openPanel(page, "output");
    await settled(page);
    // Heard of, the sign-out would take the window away once the name is put away below.
    await missesTheSignOut(page);
    await halfTypeName(page);
    await signOutIn(other);
    await page.locator("#confirmProfileNameButton").click();
    await refusedOnce(page);
    await page.locator("#stepMessagePopupClose").click();
    await page.locator("#cancelProfileNameButton").click();
    await run.openPanel(page, "output");
    const cells = page.locator('#pricingMatchesBody [data-output-edit-field="unit_price_override"]');
    const box = page.locator('#pricingMatchesBody [data-output-editor-field="unit_price_override"]');
    const prices = async () => (await run.record(id)).draft_state.outputRows.map((row) => Number(row.unit_price_override)).filter(Boolean);
    await cells.nth(1).dblclick();
    await box.fill("55");
    await page.keyboard.press("Enter");
    await cells.first().dblclick();
    await box.fill("7");
    await signInAt(other);
    const on = await goesOn(page);
    for (const until = Date.now() + 10000; Date.now() < until && !(await prices()).includes(55);) await page.waitForTimeout(250);
    const typing = await page.evaluate(() => ({ typed: document.querySelector("#pricingMatchesBody [data-output-editor-field]")?.value, focus: document.activeElement?.dataset.outputEditorField }));
    const changed = await prices();
    await page.keyboard.type("7");
    await page.keyboard.press("Enter");
    await settled(page);
    const price = await prices();
    return { ok: on && typing.typed === "7" && typing.focus === "unit_price_override" && changed.includes(55) && [55, 77].every((each) => price.includes(each)), detail: { on, typing, changed, price } };
  });

  // Logout's question is still open here while the same person signs out and in again in the other window.
  await testCase("cancelAtLogoutStaysOnTheQuoteOnceSignedInAgain", async (page) => {
    const { id, other } = await twoWindows(page);
    await typeUnsaved(page, CHANGED);
    const logout = new LogoutPage(page);
    const asked = await logout.press();
    await signOutIn(other);
    const ended = await page.waitForFunction(() => state.signInEndedAtLogout, null, { timeout: 15000 }).then(() => true, () => false);
    await signInAt(other);
    await page.waitForTimeout(1000);
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await logout.cancel();
    await page.waitForTimeout(2000);
    const after = { path: new URL(page.url()).pathname, customer: await customer(page) };
    // The next change goes to the server with the one that was refused before.
    if (after.path === "/") {
      await page.locator("#projectTitleEditor").fill("Synthetic later title");
      await settled(page);
    }
    const saved = await savedCustomer(id);
    return { ok: Boolean(asked.loss) && ended && after.path === "/" && after.customer === CHANGED && saved === CHANGED, detail: { asked, ended, after, saved } };
  });

  // The same person signed in again in the other window while a delete question or a template was open in Settings here. This
  // server refuses both anyway; what counts is that each goes to it once more under the new sign-in.
  await testCase("aDeleteAndAPreviewGoOutUnderTheNewSignIn", async (page) => {
    const other = await LogoutPage.otherWindow(run, page);
    const answers = {};
    page.on("response", (response) => {
      const request = response.request();
      const { pathname } = new URL(response.url());
      if (pathname.startsWith("/api/settings/")) (answers[`${request.method()} ${pathname}`] ||= []).push(request.headers()["x-swooshz-csrf"]);
    });
    const press = async (ask) => {
      await signInAt(other);
      await page.evaluate(ask);
      return other.evaluate(() => state.csrfToken);
    };
    const tokens = [await press(() => deleteJson("/api/settings/profiles/synthetic-none?revision=0").then(() => {})),
      await press(() => quoteTemplatePreviewRequest("/api/settings/quote-templates/preview", {}).then(() => {}))];
    const sent = Object.entries(answers).filter(([name]) => /^DELETE|preview$/.test(name)).map(([, used]) => used);
    return { ok: sent.length === 2 && sent.every((used, index) => used.length === 2 && used[1] === tokens[index]), detail: { sent: sent.map((used) => used.length) } };
  }, { expectedStarts: 0 });

  // A window with a change the server lacks and a profile name half typed, which keeps it here, refused after a sign-out in
  // the other one. sent gets what the window sends to be stored from here on.
  const refusedWithAChange = async (page) => {
    const { id, other } = await twoWindows(page);
    await run.openPanel(page, "quote_company");
    await typeUnsaved(page, CHANGED, "#paymentTermsEditor");
    await halfTypeName(page);
    const logout = new LogoutPage(other);
    await signOutIn(other, logout);
    await page.locator("#confirmProfileNameButton").click();
    await refusedOnce(page);
    await page.locator("#stepMessagePopupClose").click();
    await page.unrouteAll({ behavior: "ignoreErrors" });
    const sent = [];
    page.on("request", (request) => { if (request.method() !== "GET" && !request.url().endsWith("/api/log")) sent.push(`${request.method()} ${new URL(request.url()).pathname}`); });
    return { id, other, logout, sent };
  };
  const changeIsSaved = async (id) => JSON.stringify((await run.record(id)).draft_state).includes(CHANGED);

  // Row 90. The question under the new sign-in is cut off, then answered by a proxy: the window goes on all the same.
  await testCase("aWindowGoesOnAfterAFailedQuestion", async (page) => {
    const { id, other } = await refusedWithAChange(page);
    const asked = await nextSessionAnswers(page, cutOff, proxyPage(502));
    await signInAt(other);
    const on = await goesOn(page);
    await settled(page);
    const saved = await changeIsSaved(id);
    return { ok: on && asked.length === 3 && saved, detail: { on, asked: asked.length, saved } };
  });

  // Row 90. The answer for the first person comes late, once somebody else has signed in and this window is leaving.
  await testCase("nothingGoesOutOnceSomebodyElseSignedIn", async (page) => {
    const { id, other, logout, sent } = await refusedWithAChange(page);
    // The browser's files take their time to clear, so the window is still there when the answer comes.
    await page.evaluate(() => { window.clearAllSessionFiles = () => new Promise(() => {}); });
    const { answered, release } = await holdSession(page);
    await signInAt(other);
    await answered();
    // One more question, as a save refused for its old token asks it.
    await page.evaluate(() => { void refreshSessionToken(); });
    await answered(2);
    await signOutIn(other, logout);
    const leaving = () => page.evaluate(() => state.isRecoveryScopeTransitioning);
    const late = page.waitForFunction(() => state.isRecoveryScopeTransitioning, null, { timeout: 30000 })
      .then(() => { release(); return page.waitForTimeout(1500); }).then(leaving);
    await signInAt(other, ...ANOTHER_PERSON);
    const stillLeaving = await late;
    const left = await leavesByItself(page, id);
    const saved = await changeIsSaved(id);
    return { ok: stillLeaving && left && !sent.length && !saved, detail: { stillLeaving, left, sent, saved } };
  });

  // Row 90. The same with the same person signed out once more: the window stays while the name is half typed, leaves by
  // itself once that is put away, and its change waits for the next sign-in.
  await testCase("nothingGoesOutOnceSignedOutAgain", async (page) => {
    const { id, other, logout, sent } = await refusedWithAChange(page);
    const { answered, release } = await holdSession(page);
    await signInAt(other);
    await answered();
    await signOutIn(other, logout);
    release();
    await page.waitForTimeout(3000);
    const stays = new URL(page.url()).pathname === "/";
    if (stays && await said(page)) await page.locator("#stepMessagePopupClose").click();
    if (stays) await page.locator("#cancelProfileNameButton").click();
    const ends = await reachesSignIn(page);
    const before = sent.length;
    await signInAt(page);
    await settled(page);
    const saved = await changeIsSaved(id);
    return { ok: stays && ends === "Signed out page" && !before && saved, detail: { stays, ends, before, sent, saved } };
  });
}

// A window that was refused, or could not leave, asks again by itself until it leaves or goes on.
async function asksAgain() {
  // Row 91. A name is half typed between the question and its answer: the window stays, and leaves by itself once that is
  // put away.
  await testCase("aNameStartedDuringTheQuestionHoldsTheWindowOnlyUntilItIsPutAway", async (page) => {
    const { other } = await twoWindows(page);
    const { answered, release } = await holdSession(page);
    await signOutIn(other);
    await answered();
    await halfTypeName(page);
    release();
    const refused = await popup(page);
    const stays = { path: new URL(page.url()).pathname, typed: await page.locator("#profileNameInput").inputValue().catch(() => "") };
    if (refused) await page.locator("#stepMessagePopupClose").click();
    await page.locator("#cancelProfileNameButton").click();
    const ends = await reachesSignIn(page);
    return { ok: refused.includes("Sign in is required. Keep this page open") && stays.path === "/" && stays.typed === "Synthetic booth prof" && ends === "Signed out page",
      detail: { refused, stays, ends } };
  });

  // Row 117. The refusal of a question comes once the same person has signed in again, and a name is half typed: the window asks
  // once more and goes on, with the name still in its box.
  await testCase("aRefusalAfterTheSameSignInDoesNotStopTheWindow", async (page) => {
    const { id, other } = await twoWindows(page);
    const { answered, release } = await holdSession(page);
    await signOutIn(other);
    await answered();
    await halfTypeName(page);
    await signInAt(other);
    await page.waitForTimeout(500);
    release();
    await refusedOnce(page);
    const refused = await said(page);
    const on = await goesOn(page);
    const after = { path: new URL(page.url()).pathname, said: await said(page), typed: await page.locator("#profileNameInput").inputValue() };
    if (after.said) await page.locator("#stepMessagePopupClose").click();
    await page.locator("#cancelProfileNameButton").click();
    await run.openPanel(page, "customer");
    await typeCustomer(page, CHANGED);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: refused.includes("Sign in is required") && on && after.path === "/" && !after.said && after.typed === "Synthetic booth prof" && saved === CHANGED, detail: { refused, on, after, saved } };
  });

  // Row 117. Staff type on while a slow browser stores the window's copy, so that copy is not whole: the window asks again and
  // leaves with all of it.
  await testCase("aWindowTypedInWhileItsCopyIsStoredLeaves", async (page) => {
    const { id, other } = await twoWindows(page);
    const typed = "Typed Synthetic Customer Name That Goes On";
    await page.evaluate(() => { const store = persistSessionFiles; window.persistSessionFiles = async (...args) => { await delay(600); return store(...args); }; });
    const { answered, release } = await holdSession(page);
    await signOutIn(other);
    await answered();
    await page.locator("#clientNameEditor").fill("");
    const typing = page.locator("#clientNameEditor").pressSequentially(typed, { delay: 60 }).then(() => "all typed", () => "cut");
    await page.waitForTimeout(500);
    release();
    const how = await typing;
    const ends = await reachesSignIn(page);
    await page.unrouteAll({ behavior: "ignoreErrors" });
    if (ends !== "Signed out page") return { ok: false, detail: { how, ends } };
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: how === "all typed" && saved === typed, detail: { how, ends, saved } };
  });

  // Rows 117 and 119. The browser has no room for the copy: the window asks again each time after a longer wait, a tenth of the
  // real one here, and not at once. It does not bring back the message that staff closed, and it leaves once there is room.
  await testCase("aWindowWithoutRoomForItsCopyLeavesOnceThereIsSome", async (page) => {
    const { id, other } = await twoWindows(page);
    await typeUnsaved(page, CHANGED);
    await asksSooner(page);
    await noRoomForTheCopy(page);
    const asked = [];
    page.on("request", (request) => { if (new URL(request.url()).pathname === "/api/session") asked.push(Date.now()); });
    await signOutIn(other);
    await refusedOnce(page);
    const refused = await popup(page);
    await page.locator("#stepMessagePopupClose").click();
    // As long as 25 seconds of the real waits.
    await page.waitForTimeout(2500);
    const gaps = asked.slice(1).map((at, index) => at - asked[index]);
    const stays = { path: new URL(page.url()).pathname, said: await said(page), gaps };
    await page.evaluate(() => window.roomAgain());
    const ends = await reachesSignIn(page);
    await page.unrouteAll({ behavior: "ignoreErrors" });
    if (ends !== "Signed out page") return { ok: false, detail: { refused, stays, ends } };
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: refused.includes("Sign in is required") && stays.path === "/" && !stays.said && gaps.length >= 2 && gaps.length <= 4
      && gaps.every((gap, index) => gap >= [300, 600, 1200, 3000][index]) && saved === CHANGED, detail: { refused, stays, ends, saved } };
  });

  // The same window goes on asking while staff type, letter by letter, in a box that the quote has only once it is done: a
  // custom currency, a price, a size. None of the questions takes what stands in it so far.
  await testCase("aQuestionNeverTakesWhatStaffAreTyping", async (page) => {
    const { id, other } = await twoWindows(page);
    const cells = page.locator('#pricingMatchesBody [data-output-edit-field="unit_price_override"]');
    const cell = '#pricingMatchesBody [data-output-editor-field="unit_price_override"]';
    await run.openPanel(page, "images");
    await settled(page);
    await typeUnsaved(page, CHANGED, "#knownDetails");
    await page.evaluate(() => SignInElsewhere.ASK_AGAIN_MS.fill(400));
    await noRoomForTheCopy(page);
    let asked = 0;
    page.on("request", (request) => { asked += new URL(request.url()).pathname === "/api/session"; });
    await signOutIn(other);
    await refusedOnce(page);
    await page.locator("#stepMessagePopupClose").click();
    // What stands in the box once the window has asked three times more, or "closed".
    const typed = async (selector, words) => {
      const from = asked;
      if (!await page.locator(selector).fill("", { timeout: 3000 }).then(() => true, () => false)) return "closed";
      for (const letter of words) {
        await page.keyboard.type(letter);
        await page.waitForTimeout(100);
      }
      for (const until = Date.now() + 10000; Date.now() < until && asked < from + 3;) await page.waitForTimeout(100);
      return asked < from + 3 ? "not asked" : page.evaluate((each) => document.querySelector(each)?.value ?? "closed", selector);
    };
    const own = await page.locator("#quoteCurrency").inputValue();
    await page.locator("#quoteCurrency").selectOption(await page.evaluate(() => CUSTOM_CURRENCY_VALUE));
    const currency = await typed("#quoteCurrencyCustom", "JP");
    await page.locator("#quoteCurrency").selectOption(own);
    await run.openPanel(page, "output");
    await cells.first().dblclick();
    const price = await typed(cell, "1234567");
    await page.keyboard.press("Enter");
    await run.openPanel(page, "basis");
    await page.locator("#basisReviewSurface [data-basis-quantity-edit]").first().click();
    const size = await typed("#basisReviewSurface .basis-quantity-input", "1234567");
    await page.keyboard.press("Escape");
    await page.evaluate(() => window.roomAgain());
    const ends = await reachesSignIn(page);
    await page.unrouteAll({ behavior: "ignoreErrors" });
    if (ends !== "Signed out page") return { ok: false, detail: { currency, price, size, ends } };
    await signInAt(page);
    await settled(page);
    const { quoteDetails, outputRows } = (await run.record(id)).draft_state;
    const saved = [quoteDetails.project.known_details, Number(outputRows[0].unit_price_override)];
    return { ok: currency === "JP" && price === "1234567" && size === "1234567" && saved.join() === `${CHANGED},1234567`, detail: { currency, price, size, ends, saved } };
  });

  // The first question is another matter: the window is about to leave, so what stands in an open cell goes with it, however long
  // it stood there.
  await testCase("anOpenCellGoesWithAWindowThatLeaves", async (page) => {
    await page.context().clock.install();
    const { id, other } = await twoWindows(page);
    await run.openPanel(page, "output");
    await settled(page);
    await page.locator('#pricingMatchesBody [data-output-edit-field="unit_price_override"]').first().dblclick();
    await page.locator('#pricingMatchesBody [data-output-editor-field="unit_price_override"]').fill("77");
    await page.context().clock.fastForward(20 * 60000);
    await signOutIn(other);
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    const price = Number((await run.record(id)).draft_state.outputRows[0].unit_price_override);
    return { ok: ends === "Signed out page" && price === 77, detail: { ends, price } };
  });

  // Row 89. The AI is at work when the window is signed out, and the window cannot leave, as the browser has no room for its
  // copy. Each time it goes on it says that the answer still waits, also once staff have closed the last word of it, and one
  // press reads it without asking the AI again.
  const refusedWhileTheAiWorks = async (page, other) => {
    await noRoomForTheCopy(page);
    const logout = new LogoutPage(other);
    const rounds = [];
    for (let times = 0; times < 2; times += 1) {
      await signOutIn(other, logout);
      await refusedOnce(page);
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 20000 });
      const refused = await said(page);
      await signInAt(other);
      rounds.push({ refused, on: await goesOn(page), waits: await popup(page) });
      if (rounds.at(-1).waits) await page.locator("#stepMessagePopupClose").click();
    }
    return { rounds, says: (words) => rounds.every(({ refused, on, waits }) => on && refused.includes("Sign in is required. Keep this page open") && words.test(waits)) };
  };
  await testCase("aWaitingAnalysisIsSaidEachTimeAndReadOnce", async (page, starts) => {
    const { release, other } = await analysisAndWindow(page);
    const seen = await refusedWhileTheAiWorks(page, other);
    release();
    await page.locator("#analyseAgainButton").click({ timeout: 5000 });
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 60000 }).catch(() => {});
    await settled(page);
    const after = await outcome(page);
    return { ok: seen.says(/^The analysis result could not be read\. .+Press Re-Analyse to check it again\..+ Code: RESULT_NOT_READY\.$/) && basisArrived(after) && !after.confirmOpen,
      detail: { seen, after, starts: starts.length } };
  });
  await testCase("aWaitingReReplyIsSaidEachTimeAndReadOnce", async (page) => {
    const { other } = await twoWindows(page);
    await halfTypeReMessage(page, "should be red");
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "sqm synthetic carpet tile - red", tag: null, quantity: null, unit: null }));
    const release = await cases.holdStatus(page);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => state.activeJob?.type === "basis_chat" && state.activeJob.phase === "running", null, { timeout: 30000 });
    await page.locator("#basisChatCloseButton").click();
    const seen = await refusedWhileTheAiWorks(page, other);
    release();
    await page.locator("#basisReviewSurface [data-revise-section]").first().click();
    const read = await page.waitForFunction(() => !elements.basisChatProposalActions.hidden && !elements.basisChatApplyButton.disabled, null, { timeout: 60000 }).then(() => true, () => false);
    return { ok: seen.says(/^The AI reply about ".+" could not be read\. .+Press Re on that line to check it again\..+ Code: RESULT_NOT_READY\.$/) && read, detail: { seen, read } };
    // The quote's analysis and the one Re message, whose AI is not counted here.
  }, { expectedStarts: 2, expectedCalls: 1 });

  // Row 92. Each refused try says that a sign-in is needed, also once staff have closed the last one's word.
  await testCase("theSignInMessageComesBackAtEachTry", async (page) => {
    const { other } = await twoWindows(page);
    await halfTypeName(page);
    await signOutIn(other);
    const seen = [];
    for (let tries = 0; tries < 2; tries += 1) {
      // Both are refused before the message is closed: on a slow computer the later refusal would bring it back.
      await page.locator("#confirmProfileNameButton").click();
      await page.waitForFunction(() => !state.profileSaveBusy);
      await page.evaluate(async () => { await getJson("/api/quote-sessions"); });
      await refusedOnce(page);
      seen.push(await popup(page));
      if (seen.at(-1)) await page.locator("#stepMessagePopupClose").click();
      seen.push(await said(page));
    }
    return { ok: seen.length === 4 && [0, 2].every((at) => seen[at].includes("Sign in is required. Keep this page open")) && !seen[1] && !seen[3], detail: { seen } };
  });

  // Row 92. The same person signs in while the refused window still waits for a slow sign-out in a third window: it says
  // nothing of a sign-in once it has gone on.
  await testCase("aSignInDuringTheWaitTakesTheMessageBack", async (page) => {
    const { other } = await twoWindows(page);
    const slow = await page.context().newPage();
    await slow.goto(run.server.baseUrl + "/signed-out");
    const lock = await page.evaluate(() => Logout.LOCK);
    await halfTypeName(page);
    await slow.evaluate((name) => new Promise((held) => {
      navigator.locks.request(name, { mode: "shared" }, () => { held(); return new Promise((resolve) => { window.finishSignOut = resolve; }); });
    }), lock);
    await signOutIn(other);
    await page.locator("#confirmProfileNameButton").click();
    await page.waitForFunction(() => state.authenticationRecoveryRequested && Boolean(authenticationRecoveryPromise), null, { timeout: 15000 });
    await signInAt(other);
    await page.waitForTimeout(1000);
    await slow.evaluate(() => window.finishSignOut());
    const on = await goesOn(page);
    await page.waitForTimeout(1500);
    const after = await said(page);
    return { ok: on && !after, detail: { on, after } };
  });
}

// Row 130. Windows that could not leave at first, each with a box opened afterwards and left open: five minutes after the last
// key, press or input each one leaves. What stood in the box never becomes the quote's: staff read it. Only a description keeps
// its words. One without room for its copy stays, and once the same person signs in elsewhere it goes on and says it at once.
async function leftAlone() {
  await testCase("aBoxLeftOpenHoldsTheWindowForFiveMinutes", async (page) => {
    const WORDS = "sqm synthetic carpet tile, typed while signed out";
    const cell = (field) => async (at) => {
      await run.openPanel(at, "output");
      await at.locator(`#pricingMatchesBody [data-output-edit-field="${field}"]`).first().dblclick();
      return at.locator(`#pricingMatchesBody [data-output-editor-field="${field}"]`);
    };
    const size = async (at) => {
      await run.openPanel(at, "basis");
      await at.locator("#basisReviewSurface [data-basis-quantity-edit]").first().click();
      return at.locator("#basisReviewSurface .basis-quantity-input");
    };
    const currency = async (at) => {
      await run.openPanel(at, "images");
      await at.locator("#quoteCurrency").selectOption(await at.evaluate(() => CUSTOM_CURRENCY_VALUE));
      return at.locator("#quoteCurrencyCustom");
    };
    // The box, what is typed in it (null: nothing) and what staff read once they are signed in again.
    const boxes = { price: [cell("unit_price_override"), "5", "5"], priceOnlyOpened: [cell("unit_price_override"), null, ""], priceEmptied: [cell("unit_price_override"), "", ""],
      quantity: [cell("quantity"), "3", "3"], quantityEmptied: [cell("quantity"), "", ""], unit: [cell("unit"), "s", "s"], unitOnlyOpened: [cell("unit"), null, ""],
      size: [size, "3", "3"], sizeOnlyOpened: [size, null, ""], sizeEmptied: [size, "", ""], currency: [currency, "JP", "JP"], currencyEmptied: [currency, "", ""],
      descriptionEmptied: [cell("description"), "", ""], description: [cell("description"), WORDS, ""] };
    await page.context().clock.install();
    const { id, other } = await twoWindows(page);
    const quote = async () => {
      const { draft_state: { outputRows: [row], quoteBasisSections: [{ lines: [line] }], quoteDetails } } = await run.record(id);
      return [row.description, row.quantity, row.unit, row.effective_unit_price, line.quantity, quoteDetails.currency].map(String);
    };
    const before = await quote();
    // Somebody is there: a key, a press alone, or input without either, as dictation and the mouse's Paste give. Every half minute.
    const touches = { typing: (box) => box.press("End"), pressing: (box) => box.click(), pasting: (box) => box.fill("5") };
    const windows = {};
    await Promise.all([...Object.keys(boxes), ...Object.keys(touches), "noRoom"].map(async (name) => {
      const at = windows[name] = await LogoutPage.otherWindow(run, page);
      await run.openDashboardQuote(at, id);
      await settled(at);
      // It cannot leave at first: another window is still signing out.
      await at.evaluate(() => {
        const { settledElsewhere } = Logout;
        Logout.settledElsewhere = async () => false;
        window.signOutIsDone = () => { Logout.settledElsewhere = settledElsewhere; };
      });
    }));
    await page.close();
    await signOutIn(other);
    const open = {};
    await Promise.all(Object.entries(windows).map(async ([name, at]) => {
      await refusedOnce(at);
      await at.locator("#stepMessagePopupClose").click();
      const [opens, words] = boxes[name] || boxes.price;
      open[name] = await opens(at);
      if (words !== null) await open[name].fill(words);
      if (name === "noRoom") await noRoomForTheCopy(at);
      await at.evaluate(() => window.signOutIsDone());
    }));
    // Each window asks again every 30 seconds.
    const wait = async (minutes) => {
      for (let half = 0; half < minutes * 2; half += 1) {
        await Promise.all(Object.entries(touches).map(([name, touch]) => touch(open[name]).catch(() => {})));
        await other.context().clock.fastForward(30000);
        await other.waitForTimeout(400);
      }
    };
    const here = () => Object.entries(windows).filter(([, at]) => new URL(at.url()).pathname === "/").map(([name]) => name);
    await wait(4);
    const stay = here();
    await wait(2);
    await Promise.all(Object.keys(boxes).map((name) => windows[name].waitForURL((url) => url.pathname === "/signed-out", { timeout: 5000 }).catch(() => {})));
    const stayOn = here(), typed = await Promise.all(Object.keys(touches).map((name) => open[name].inputValue({ timeout: 2000 }).catch(() => "gone")));
    await Promise.all(Object.keys(touches).map((name) => windows[name].close()));
    if (stayOn.sort().join() !== [...Object.keys(touches), "noRoom"].sort().join()) return { ok: false, detail: { stay, stayOn, typed } };
    const message = (at) => at.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingMessage.textContent));
    const unsaid = [await open.noRoom.count(), await message(windows.noRoom)];
    const wrong = [];
    const signsInAgain = async (name) => {
      const at = windows[name], words = boxes[name][2];
      await at.goto(run.server.baseUrl);
      await LogoutPage.booted(at);
      await settled(at);
      const read = await message(at);
      if (!(words ? read.startsWith(`You were typing "${words}"`) : !read)) wrong.push([name, read]);
    };
    await signInAt(other);
    const on = await goesOn(windows.noRoom);
    await windows.noRoom.waitForTimeout(300);
    const saidAtOnce = await message(windows.noRoom);
    await windows.noRoom.close();
    await Promise.all(Object.keys(boxes).filter((name) => name !== "description").map(signsInAgain));
    const after = await quote();
    await signsInAgain("description");
    const described = (await quote()).slice(0, 3);
    return { ok: stay.length === Object.keys(windows).length && typed.join() === "5,5,5" && !wrong.length && unsaid.join() === "0," && on
      && saidAtOnce === 'You were typing "5" when this page was left, and it was not saved. Enter it again. Code: NEEDS_INPUT.' && after.join() === before.join() && described.join() === [WORDS, ...before.slice(1, 3)].join(),
      detail: { before, after, described, stay, stayOn, typed, wrong, unsaid, on, saidAtOnce } };
  });

  // Without room for its own copy a window stays, and closes one box after the other. Staff read all of them once it goes on,
  // except one they gave something else since (#209 row 135).
  const PRICE = "unit_price_override";
  const openCell = async (page, field) => {
    await run.openPanel(page, "output");
    await page.locator(`#pricingMatchesBody [data-output-edit-field="${field}"]`).first().dblclick();
    return page.locator(`#pricingMatchesBody [data-output-editor-field="${field}"]`).first();
  };
  const openSize = async (page) => {
    await run.openPanel(page, "basis");
    await page.locator("#basisReviewSurface [data-basis-quantity-edit]").first().click();
    return page.locator("#basisReviewSurface .basis-quantity-input");
  };
  const types = async (page, field, words) => {
    const box = await openCell(page, field);
    await box.fill(words);
    // Enter starts a new line in a description.
    await box.press(field === "description" ? "Tab" : "Enter");
  };
  const windowThatClosed = async (page, ...boxes) => {
    await page.context().clock.install();
    const { id, other } = await twoWindows(page);
    await noRoomForTheCopy(page);
    // It cannot leave at first: another window is still signing out.
    await page.evaluate(() => {
      const { settledElsewhere } = Logout;
      Logout.settledElsewhere = async () => false;
      window.signOutIsDone = () => { Logout.settledElsewhere = settledElsewhere; };
    });
    await signOutIn(other);
    await refusedOnce(page);
    await page.locator("#stepMessagePopupClose").click();
    const closed = [];
    for (const [opens, words] of boxes) {
      const box = await opens(page);
      await box.fill(words);
      await page.evaluate(() => window.signOutIsDone());
      for (let half = 0; half < 12 && await box.count(); half += 1) {
        await page.context().clock.fastForward(30000);
        await page.waitForTimeout(300);
      }
      closed.push(await box.count());
    }
    return { id, other, closed: closed.every((left) => !left) };
  };
  const price = (page) => openCell(page, PRICE), quantity = (page) => openCell(page, "quantity");
  const notKept = (words) => `You were typing ${words} when this page was left, and it was not saved. Enter it again. Code: NEEDS_INPUT.`;
  const readsNext = async (page) => {
    await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 5000 }).catch(() => {});
    return page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingMessage.textContent));
  };
  const savedRow = async (page, id) => {
    await page.locator("#excelGeneratingCloseButton").click({ timeout: 2000 }).catch(() => {});
    await settled(page);
    return (await run.record(id)).draft_state.outputRows[0];
  };

  await testCase("everyBoxAWindowClosedIsNamedExceptOneTypedAgain", async (page) => {
    const { id, other, closed } = await windowThatClosed(page, [price, "5"], [quantity, "3"], [openSize, "4"]);
    await types(page, PRICE, "7");
    await signInAt(other);
    const on = await goesOn(page), read = await readsNext(page), row = await savedRow(page, id);
    return { ok: on && closed && read === notKept('"3" and "4"') && Number(row.effective_unit_price) === 7 && Number(row.quantity) !== 3, detail: { on, closed, read, row } };
  });

  await testCase("aClosedPriceIsNamedAfterAnotherUnitAndOtherWordsForItsLine", async (page) => {
    const { id, other, closed } = await windowThatClosed(page, [price, "5"]);
    await types(page, "unit", "sets");
    await types(page, "description", "Synthetic other words");
    await signInAt(other);
    const on = await goesOn(page), read = await readsNext(page), row = await savedRow(page, id);
    return { ok: on && closed && read === notKept('"5"') && row.unit === "sets" && row.description === "Synthetic other words", detail: { on, closed, read, row } };
  });

  await testCase("aClosedPriceIsNotNamedOnceItsLineIsIncluded", async (page) => {
    const { id, other, closed } = await windowThatClosed(page, [price, "5"], [quantity, "3"]);
    await openCell(page, PRICE);
    await page.locator("#pricingMatchesBody [data-output-included-action]").click();
    await signInAt(other);
    const on = await goesOn(page), read = await readsNext(page), row = await savedRow(page, id);
    return { ok: on && closed && read === notKept('"3"') && row.price_mode === "Included", detail: { on, closed, read, row } };
  });

  // The message waits behind a box that staff have open as the window goes on, and what they do in that box is saved first.
  await testCase("aClosedPriceIsNamedAfterTheDeleteQuestion", async (page) => {
    const { id, other, closed } = await windowThatClosed(page, [price, "5"]);
    const rows = () => page.evaluate(() => state.outputRows.length), before = await rows();
    await page.locator("[data-output-delete-row]").nth(1).click();
    await signInAt(other);
    const on = await goesOn(page);
    await settled(page);
    const behind = await page.evaluate(() => !elements.outputDeleteModal.hidden && elements.excelGeneratingModal.hidden);
    await page.locator("#confirmOutputDeleteButton").click();
    const read = await readsNext(page), deleted = before - await rows(), row = await savedRow(page, id);
    return { ok: on && closed && behind && deleted === 1 && read === notKept('"5"'), detail: { on, closed, behind, deleted, read, row } };
  });

  await testCase("theOthersAreNamedWhenResetDraftPutBackOneClosedSize", async (page) => {
    const sizedBefore = async () => {
      const box = await openSize(page);
      await box.fill("9");
      await box.press("Enter");
      return openSize(page);
    };
    const size = () => page.evaluate(() => state.quoteBasisSections[0].lines[0].quantity);
    const { other, closed } = await windowThatClosed(page, [price, "5"], [sizedBefore, "4"]);
    const before = await size();
    await page.locator("#resetQuoteBasisButton").click();
    await page.locator("#confirmResetDraftButton").waitFor({ state: "visible", timeout: 5000 });
    await signInAt(other);
    const on = await goesOn(page);
    await settled(page);
    const behind = await page.evaluate(() => waitingQuoteNotice.notices.map(({ message }) => message).join());
    await page.locator("#confirmResetDraftButton").click();
    const read = await readsNext(page), after = await size();
    return { ok: on && closed && behind === notKept('"5" and "4"') && Number(before) === 9 && Number(after) !== 9 && read === notKept('"5"'),
      detail: { on, closed, behind, before, after, read } };
  });
}

// Most of these windows miss the sign-out, which their next request then finds out.
async function samePerson() {
  await testCase("theChangeIsThereAfterSigningInAgain", async (page) => {
    const { id, other } = await twoWindows(page);
    await missesTheSignOut(page);
    const pressed = await signOutIn(other);
    await typeCustomer(page, CHANGED);
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    await run.openDashboardQuote(page, id);
    const shown = await customer(page);
    return { ok: pressed.signedOut && ends === "sign-in form" && saved === CHANGED && shown === CHANGED, detail: { pressed, ends, saved, shown } };
  });

  // The picture is only in this browser's file store until the next sign-in. The server refuses the save that carries it
  // without reading it, so the page may see a cut connection instead of the refusal.
  await testCase("aPictureAddedAfterItIsKept", async (page) => {
    const { id, other } = await twoWindows(page);
    await missesTheSignOut(page);
    await run.openPanel(page, "images");
    await signOutIn(other);
    const buffer = await run.png(page, 320, 200);
    await page.locator("#imageInput").setInputFiles({ name: "added-later.png", mimeType: "image/png", buffer });
    await page.locator("#fileList .file-item").nth(1).waitFor({ state: "visible" });
    await page.locator('button[data-side-panel="basis"]').first().click();
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    await run.openDashboardQuote(page, id);
    const files = await page.evaluate(() => state.images.map((image) => ({ name: image.name, bytes: String(image.data_url || "").length })));
    const added = files.find((file) => file.name === "added-later.png");
    return { ok: ends === "sign-in form" && files.length === 2 && added?.bytes > buffer.length, detail: { ends, files, sent: buffer.length } };
  });

  // The other window signs in again before this one: opening it must not clear away the copy waiting here.
  await testCase("theOtherWindowSigningInFirstLeavesTheCopy", async (page) => {
    const { id, other } = await twoWindows(page);
    await missesTheSignOut(page);
    await signOutIn(other);
    await typeCustomer(page, CHANGED);
    const ends = await reachesSignIn(page);
    await signInAt(other);
    await page.goto(run.server.baseUrl);
    await LogoutPage.booted(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: ends === "sign-in form" && saved === CHANGED, detail: { ends, saved } };
  });

  // Signed in again in the other window with this one untouched: it goes on, and a refresh still finds its own quote.
  await testCase("aRefreshStillFindsTheWindowsOwnQuote", async (page) => {
    const { id, other } = await twoWindows(page);
    await missesTheSignOut(page);
    await signOutIn(other);
    await signInAt(other);
    await typeCustomer(page, CHANGED);
    await run.openPanel(page, "images");
    await settled(page);
    await page.reload();
    await LogoutPage.booted(page);
    const after = await page.evaluate(() => ({ view: state.activeAppView, quote: state.quoteSessionId, files: state.images.filter((image) => referenceFileHasPayload(image)).length }));
    const saved = await savedCustomer(id);
    return { ok: after.view === "quote" && after.quote === id && after.files === 1 && saved === CHANGED, detail: { after, saved } };
  });

  // The other window has signed out on the server and is still clearing this browser when this one finds out.
  // The word of it may arrive only after that wait, so it goes to the Signed out page without it.
  await testCase("aSignOutStillUnderWayDoesNotTakeTheChange", async (page) => {
    const { id, other } = await twoWindows(page);
    await missesTheSignOut(page);
    const answer = await logoutUnderWay(other);
    await typeCustomer(page, CHANGED);
    await page.waitForFunction(() => state.authenticationRecoveryRequested, null, { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(1500);
    answer();
    await other.waitForURL("**/signed-out", { timeout: 20000 });
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: ends === "Signed out page" && saved === CHANGED, detail: { ends, saved } };
  });

  // Row 120. This window stayed open over a first Logout, after which the browser no longer shows it the other windows' locks.
  // What is changed here while a second Logout is under way waits for the next sign-in all the same.
  await testCase("aSecondSignOutStillUnderWayDoesNotTakeTheChange", async (page) => {
    const { id, other } = await twoWindows(page);
    await halfTypeName(page);
    await signOutIn(other);
    await signInAt(other);
    await page.locator("#cancelProfileNameButton").click();
    await run.openPanel(page, "customer");
    await settled(page);
    await missesTheSignOut(page);
    const answer = await logoutUnderWay(other);
    await typeCustomer(page, CHANGED);
    await page.waitForFunction(() => state.authenticationRecoveryRequested, null, { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(1500);
    const meanwhile = new URL(page.url()).pathname;
    answer();
    await other.waitForURL("**/signed-out", { timeout: 20000 });
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: meanwhile === "/" && ends === "Signed out page" && saved === CHANGED, detail: { meanwhile, ends, saved } };
  });

  // Row 120. A Logout in the other window that fails is no sign-out: a sign-in that has ended meanwhile goes to the sign-in form.
  // One whose window is closed halfway never says how it ended: this window goes on once the longest sign-out would be over.
  await testCase("aSignOutThatFailsOrNeverEndsElsewhereHoldsNobody", async (page) => {
    const { id, other } = await twoWindows(page);
    const fails = await logoutUnderWay(other, (route) => json(503, { status: "failed", errors: ["Synthetic outage"] })(route));
    await nextSessionAnswers(page, json(401, { status: "auth_required" }));
    await page.evaluate(() => { void getJson("/api/session"); });
    await page.waitForTimeout(700);
    const waits = new URL(page.url()).pathname;
    fails();
    const failed = { said: await popup(other), ends: await reachesSignIn(page) };
    await other.locator("#stepMessagePopupClose").click();
    await other.unroute("**/logout");
    await signInAt(page);
    await run.openDashboardQuote(page, id);
    await run.openPanel(page, "customer");
    await settled(page);
    // Under the new sign-in, so the server takes its Logout at the first try.
    await other.reload();
    await LogoutPage.booted(other);
    await page.evaluate(() => { Logout.ELSEWHERE_LIMIT_MS = 2000; });
    await logoutUnderWay(other);
    await typeCustomer(page, CHANGED);
    await other.close();
    const ends = await reachesSignIn(page);
    await signInAt(page);
    await settled(page);
    const saved = await savedCustomer(id);
    return { ok: waits === "/" && failed.said.includes("You are still signed in") && failed.ends === "sign-in form" && ends === "Signed out page" && saved === CHANGED, detail: { waits, failed, ends, saved } };
  });

  // Row 114. A pricing reference picked on Upload, which Next has not taken: a new sign-in stays on its quote with the pick, as a
  // refresh does. First with all else saved, then with a change beside it that is not.
  await testCase("aPickedPricingReferenceIsThereAfterANewSignIn", async (page) => {
    await run.addPricingReference(SECOND_REFERENCE);
    await page.reload();
    await LogoutPage.booted(page);
    await cases.finishedQuote(page);
    const id = await quoteId(page);
    const signsInAgain = async () => {
      await page.context().clearCookies();
      await page.evaluate(() => { void getJson("/api/quote-sessions"); });
      const ends = await reachesSignIn(page);
      await page.unrouteAll({ behavior: "ignoreErrors" });
      await signInAt(page);
      await settled(page);
      return { ends, ...await page.evaluate(() => ({ view: state.activeAppView, quote: state.quoteSessionId, picked: elements.profileSelect.selectedOptions[0]?.textContent,
        own: state.pricingReferenceId, asked: !elements.resetDraftConfirmModal.hidden, said: stepMessagePopup.isOpen() })) };
    };
    await run.openPanel(page, "images");
    const own = await page.evaluate(() => state.pricingReferenceId);
    await page.locator("#profileSelect").selectOption({ label: SECOND_REFERENCE });
    const allSaved = await signsInAgain();
    const stays = (seen) => seen.ends === "sign-in form" && seen.view === "quote" && seen.quote === id && seen.picked === SECOND_REFERENCE && seen.own === own && !seen.asked && !seen.said;
    if (!stays(allSaved)) return { ok: false, detail: { allSaved } };
    // On Upload: the later steps wait for Next to take the pick.
    await typeUnsaved(page, CHANGED, "#knownDetails");
    const withAChange = await signsInAgain();
    const saved = (await run.record(id)).draft_state.quoteDetails.project.known_details;
    return { ok: stays(withAChange) && saved === CHANGED, detail: { allSaved, withAChange, saved } };
  });

  // A window with nothing unsaved, closed or put in the background once the other one signed out: the browser stays cleared.
  const left = async (logout) => (await logout.leftBehind()).filter((name) => !name.startsWith("swooshz_tab_seen"));
  await testCase("anUntouchedWindowHiddenOrClosedAfterItKeepsNothing", async (page) => {
    const { id, other } = await twoWindows(page);
    const untouched = { hidden: other, closed: await LogoutPage.otherWindow(run, page) };
    for (const each of Object.values(untouched)) {
      await run.openDashboardQuote(each, id);
      await settled(each);
      await missesTheSignOut(each);
    }
    const logout = new LogoutPage(page);
    const pressed = await signOutIn(page, logout);
    const kept = { atOnce: await left(logout) };
    for (const [way, each] of Object.entries(untouched)) {
      await leave[way](each);
      kept[way] = await left(logout);
    }
    return { ok: pressed.signedOut && Object.values(kept).every((names) => !names.length), detail: { id, pressed, kept } };
  });

  // A new quote no server holds yet is unsaved work: its window still keeps it.
  await testCase("aNewQuoteNotSavedYetIsStillKept", async (page) => {
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageInput").setInputFiles({ name: "new.png", mimeType: "image/png", buffer: await run.png(page, 320, 200) });
    await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
    await missesTheSignOut(page);
    const logout = new LogoutPage(await LogoutPage.otherWindow(run, page));
    await signOutIn(logout.page, logout);
    const cleared = await left(logout);
    await leave.hidden(page);
    const after = await left(logout);
    return { ok: !cleared.length && after.some((key) => key.startsWith("swooshz_quote_session")), detail: { cleared, after } };
  }, { expectedStarts: 0 });

  // So is an analysis whose answer only this window takes.
  await testCase("aRunningAnalysisIsStillKept", async (page) => {
    await page.route("**/api/jobs/job-*", (route) => json(200, { status: "running" })(route));
    await cases.start(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    await missesTheSignOut(page);
    const logout = new LogoutPage(await LogoutPage.otherWindow(run, page));
    await signOutIn(logout.page, logout);
    const cleared = await left(logout);
    await leave.hidden(page);
    const after = await left(logout);
    return { ok: !cleared.length && after.some((key) => key.startsWith("swooshz_quote_session")), detail: { cleared, after } };
  });
  // Two windows on one quote: the AI's question back in one is there again at the next sign-in, and so is what is still open
  // in a box in the other, which is said then.
  await testCase("aQuestionOfTheAiAndASizeStillOpenAreStillKept", async (page) => {
    const { id, other: typing } = await twoWindows(page);
    await run.openPanel(page, "basis");
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ question: "Which synthetic red?" }));
    await page.locator("#basisReviewSurface .basis-line-tool").first().click();
    await page.locator("#basisChatPrompt").fill("should be red");
    await page.locator("#basisChatSendButton").click();
    const asked = () => state.basisChat.completionNotice?.kind === "clarification";
    await page.waitForFunction(asked, null, { timeout: 60000 });
    await settled(page);
    await run.openDashboardQuote(typing, id);
    await run.openPanel(typing, "basis");
    await settled(typing);
    const [askedTab, typingTab] = [await page.evaluate(() => browserTabRecovery.id), await typing.evaluate(() => browserTabRecovery.id)];
    await missesTheSignOut(page);
    await missesTheSignOut(typing);
    const logout = new LogoutPage(await LogoutPage.otherWindow(run, page));
    await signOutIn(logout.page, logout);
    const cleared = await left(logout);
    const copies = async () => (await left(logout)).filter((key) => key.startsWith("swooshz_quote_session"));
    await leave.hidden(page);
    const ofQuestion = await copies();
    await typing.locator("#basisReviewSurface [data-basis-quantity-edit]").first().click();
    await typing.locator("#basisReviewSurface .basis-quantity-input").first().fill("none");
    await leave.closed(typing);
    const ofBoth = await copies();
    await page.reload();
    await signInAt(page);
    await settled(page);
    const after = await page.evaluate(() => ({ view: state.activeAppView, text: elements.basisChatMessages.innerText }));
    const kept = ofQuestion.some((key) => key.endsWith(askedTab)) && ofBoth.some((key) => key.endsWith(typingTab));
    return { ok: !cleared.length && kept && after.view === "quote" && await page.evaluate(asked) && after.text.includes("Which synthetic red?"),
      detail: { cleared, askedTab, typingTab, ofQuestion, ofBoth, after } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  await testCase("anAnalysisSignedOutHalfWayFinishes", async (page) => {
    const { release, id, other } = await analysisAndWindow(page);
    const asked = await signOutIn(other);
    const ends = await reachesSignIn(page);
    release();
    await signIn(page, run.server.baseUrl);
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 60000 }).catch(() => {});
    await settled(page);
    const after = { quote: await quoteId(page), ...await outcome(page) };
    return { ok: !asked.signedOut && ends === "Signed out page" && after.quote === id && basisArrived(after), detail: { asked, ends, after } };
  });
}

async function anotherPerson() {
  // A name no other case saved: every quote of this run is on the Dashboard of both people.
  const PRIVATE = "Private Synthetic Customer";
  const THEIRS = "Next Person Synthetic Customer";
  const stored = (page, text) => page.evaluate((words) => Object.values(localStorage).some((value) => value.includes(words)), text);
  // Whose files this browser's file store holds, one mark for each file.
  const filesOf = (page) => page.evaluate(async () => {
    const db = await openSessionFileDb();
    return new Promise((resolve) => {
      const reading = db.transaction(QUOTE_SESSION_FILE_STORE_NAME).objectStore(QUOTE_SESSION_FILE_STORE_NAME).getAll();
      reading.onsuccess = () => resolve(reading.result.map((file) => (file.browserRecoveryScope === currentBrowserRecoveryScope() ? "own" : "other")));
    });
  });
  // Rows 42 and 68. The first person's window slept through all of it, with a change of its own. What it stores then goes, and
  // the next person's unsaved change and files stay: at their refresh, and when the old window finds out and leaves.
  await testCase("theNextPersonsWorkIsLeftAlone", async (page) => {
    const { id, other } = await twoWindows(page);
    await hearsNothing(page);
    await typeUnsaved(page, PRIVATE);
    await signOutIn(other);
    await signInAt(other, ...ANOTHER_PERSON);
    await run.openDashboardQuote(other, id);
    await run.openPanel(other, "customer");
    await typeUnsaved(other, THEIRS);
    const theirs = { typed: await stored(other, THEIRS), files: await filesOf(other) };
    await leave.hidden(page);
    const late = await stored(other, PRIVATE);
    await other.reload();
    await LogoutPage.booted(other);
    Object.assign(theirs, { refreshed: await customer(other), filesRefreshed: await filesOf(other) });
    // Their last choices, as a pick of a pricing reference stores them.
    const choices = () => other.evaluate(() => localStorage.getItem(LAST_SELECTION_STORAGE_KEY));
    await other.evaluate(() => saveLastSelectionPatch({}));
    theirs.choices = await choices();
    const cleared = !await stored(other, PRIVATE);
    // The old window's next request finds the next person signed in.
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await page.evaluate(() => { void getJson("/api/session").then(({ data }) => applySessionData(data)); });
    const left = await leavesByItself(page, id);
    Object.assign(theirs, { after: await stored(other, THEIRS), filesAfter: await filesOf(other), choicesStay: Boolean(theirs.choices) && await choices() === theirs.choices });
    await other.reload();
    await LogoutPage.booted(other);
    theirs.shown = await customer(other);
    const first = await traces(page, { text: PRIVATE, id: "" });
    const filesStay = [theirs.filesRefreshed, theirs.filesAfter].every((files) => files.length > 0 && files.every((file) => file === "own"));
    return { ok: late && cleared && left && theirs.typed && theirs.refreshed === THEIRS && theirs.after && theirs.shown === THEIRS && filesStay && theirs.choicesStay
      && !first.shown && !first.stored.length, detail: { late, cleared, left, theirs, first } };
  });

  // Row 42. The window's browser refuses its storage: the first person's quote leaves the screen all the same.
  await testCase("aWindowWithoutItsStorageLeavesToo", async (page) => {
    const { id, other } = await twoWindows(page);
    await missesTheSignOut(page);
    await refusesStorage(page, "localStorage", "sessionStorage", "indexedDB");
    await signOutIn(other);
    await signInAt(other, ...ANOTHER_PERSON);
    return { ok: await leavesByItself(page, id), detail: { url: page.url() } };
  });

  // Row 68. That window cannot read whose copies are here: the files of the person signed in now stay all the same.
  await testCase("aWindowWithoutItsStorageLeavesTheNextPersonsFiles", async (page) => {
    const { id, other } = await twoWindows(page);
    await hearsNothing(page);
    await signOutIn(other);
    await signInAt(other, ...ANOTHER_PERSON);
    await run.openDashboardQuote(other, id);
    await run.openPanel(other, "customer");
    await typeUnsaved(other, THEIRS);
    const before = await filesOf(other);
    await refusesStorage(page, "localStorage");
    await page.evaluate(() => { void getJson("/api/session").then(({ data }) => applySessionData(data)); });
    const left = await leavesByItself(page, id);
    const after = await filesOf(other);
    return { ok: left && before.includes("own") && after.filter((file) => file === "own").length === before.filter((file) => file === "own").length, detail: { left, before, after } };
  });

  // A half-typed message keeps the window open for the first person only.
  await testCase("anotherPersonNeverSeesTheHalfTypedMessage", async (page) => {
    const { id, other } = await twoWindows(page);
    await halfTypeReMessage(page, PRIVATE);
    await signOutIn(other);
    await signInAt(other, ...ANOTHER_PERSON);
    const left = await leavesByItself(page, id);
    const [first, second] = [await traces(page, { text: PRIVATE, id }), await traces(other, { text: PRIVATE, id })];
    return { ok: left && nothing(first) && nothing(second), detail: { left, first, second } };
  });

  // Row 37. Somebody else signed in, which the first window missed: its Logout is not theirs, so they stay signed in.
  await testCase("anOldWindowsLogoutDoesNotSignTheNextPersonOut", async (page) => {
    const { id, other } = await twoWindows(page);
    await hearsNothing(page);
    await signOutIn(other);
    await signInAt(other, ...ANOTHER_PERSON);
    await page.locator("#topbarLogoutLink").click();
    const left = await leavesByItself(page, id);
    const session = await other.evaluate(() => fetch("/api/session").then((response) => response.status));
    return { ok: left && session === 200, detail: { left, session } };
  });

  // The change is still on the first window's screen, not saved, when another person signs in.
  await testCase("anotherPersonNeverSeesTheOpenQuote", async (page) => {
    const { id, other } = await twoWindows(page);
    await missesTheSignOut(page);
    await page.route(SAVES, onlyPosts(json(503, { status: "failed", errors: ["Synthetic outage"] })));
    await typeCustomer(page, PRIVATE);
    await page.waitForFunction((text) => Object.values(localStorage).some((value) => value.includes(text)), PRIVATE, { timeout: 15000 });
    await signOutIn(other);
    await signInAt(other, ...ANOTHER_PERSON);
    const left = await leavesByItself(page, id);
    const [first, second] = [await traces(page, { text: PRIVATE, id }), await traces(other, { text: PRIVATE, id })];
    return { ok: left && nothing(first) && nothing(second), detail: { left, first, second } };
  });

  // The change waits for the first person's next sign-in, and another person signs in instead, in either window.
  for (const [name, where] of [["anotherPersonInTheSameWindowGetsNothing", "first"], ["anotherPersonInTheOtherWindowGetsNothing", "second"]]) {
    await testCase(name, async (page) => {
      const { id, other } = await twoWindows(page);
      await missesTheSignOut(page);
      await signOutIn(other);
      await typeCustomer(page, PRIVATE);
      const ends = await reachesSignIn(page);
      const kept = await other.evaluate((text) => Object.values(localStorage).some((value) => value.includes(text)), PRIVATE);
      const [signsIn, opens] = where === "first" ? [page, other] : [other, page];
      await signInAt(signsIn, ...ANOTHER_PERSON);
      await opens.goto(run.server.baseUrl);
      await LogoutPage.booted(opens);
      const [first, second] = [await traces(page, { text: PRIVATE, id }), await traces(other, { text: PRIVATE, id })];
      // The first person signs in once more: the change was dropped for good, and the quote is as it was saved.
      await signInAt(signsIn);
      const saved = await savedCustomer(id);
      return { ok: ends === "sign-in form" && kept && nothing(first) && nothing(second) && saved === "Synthetic Customer", detail: { ends, kept, first, second, saved } };
    });
  }

  // The window with the analysis stores its copy again after the sign-out; another person's sign-in takes it away.
  await testCase("anotherPersonNeverSeesTheRunningAnalysis", async (page) => {
    const { id, other } = await analysisAndWindow(page);
    let polls = 0;
    page.on("response", (response) => { if (/\/api\/jobs\/job-/.test(response.url())) polls += 1; });
    await signOutIn(other);
    const ends = await reachesSignIn(page);
    const kept = await other.evaluate((quote) => Object.values(localStorage).some((value) => value.includes(quote)), id);
    await signInAt(other, ...ANOTHER_PERSON);
    await page.goto(run.server.baseUrl);
    await LogoutPage.booted(page);
    await page.waitForTimeout(1500);
    const [first, second] = [await traces(page, { id }), await traces(other, { id })];
    return { ok: ends === "Signed out page" && kept && nothing(first) && nothing(second), detail: { ends, kept, polls, first, second } };
  });

  // Same, with the analysis still on screen because its window has not asked the server since the sign-out.
  await testCase("anotherPersonNeverSeesTheAnalysisOnScreen", async (page) => {
    await page.route("**/api/jobs/job-*", (route) => json(200, { status: "running" })(route));
    await cases.start(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running" && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    const id = await quoteId(page);
    await missesTheSignOut(page);
    const other = await LogoutPage.otherWindow(run, page);
    await signOutIn(other);
    await signInAt(other, ...ANOTHER_PERSON);
    const left = await leavesByItself(page, id);
    const [first, second] = [await traces(page, { id }), await traces(other, { id })];
    return { ok: left && nothing(first) && nothing(second), detail: { left, first, second } };
  });
}

// The first person logs out with one quote saved and another only begun, and closes every tab. Another person signs in in a
// fresh tab of the same browser: an empty Dashboard and an empty New Quote, with nothing of the first person's anywhere.
async function freshTab() {
  await testCase("aFreshTabOfAnotherPersonStartsEmpty", async (page) => {
    const theirs = { customer: "Private Synthetic Customer", project: "Private Synthetic Project" };
    const notes = ["Private synthetic first notes", "Private synthetic second notes"];
    await run.buildToBasis(page, { details: theirs, knownDetails: notes[0] });
    await run.tickOpenLines(page);
    await run.confirm(page);
    await settled(page);
    const other = await LogoutPage.otherWindow(run, page);
    const picture = async (tab, name) => {
      await tab.locator("#newQuoteButton").click();
      await tab.locator("#imageIntake").waitFor({ state: "visible" });
      const empty = await tab.evaluate(() => ({ files: state.images.length, notes: elements.knownDetails.value, page: document.body.innerText }));
      await tab.locator("#imageInput").setInputFiles({ name, mimeType: "image/png", buffer: await run.png(tab, 320, 240) });
      await tab.locator("#fileList .file-item").first().waitFor({ state: "visible" });
      return empty;
    };
    await picture(other, "private-second-render.png");
    await other.locator("#knownDetails").fill(notes[1]);
    const words = [...Object.values(theirs), ...notes, "private-second-render.png", "signed-out-elsewhere-render.png", await quoteId(page)];
    await signOutIn(page);
    const tab = await page.context().newPage();
    tab.on("pageerror", (error) => run.pageErrors.push(error.message));
    await other.close();
    await page.close();
    await tab.goto(run.server.baseUrl);
    await tab.getByRole("link", { name: "Sign in", exact: true }).click();
    await signInAt(tab, ...ANOTHER_PERSON);
    // Every word of the first person's that the page holds, in a field too, or that this browser stores.
    const found = () => tab.evaluate((all) => {
      const held = [document.documentElement.innerHTML, ...[...document.querySelectorAll("input, textarea")].map((field) => field.value),
        ...[localStorage, sessionStorage].flatMap((store) => Object.entries(store).flat())].join("\n");
      return all.filter((word) => held.includes(word));
    }, words);
    const dialog = () => tab.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.textContent));
    const files = await traces(tab, { text: "", id: "" });
    const dashboard = { view: files.view, quote: files.quote, files: files.files, dialog: await dialog(), found: await found() };
    const empty = await picture(tab, "own-render.png");
    const upload = { files: empty.files, notes: empty.notes, waiting: empty.page.includes("left in another tab"), found: await found() };
    await tab.locator("#sideNextButton").click();
    await tab.locator("#analysisConfirmCancelButton").click();
    const fields = () => tab.evaluate(() => [...document.querySelectorAll("#customerDetailsPanel [contenteditable='true']")].map((field) => field.innerText.trim()).filter(Boolean));
    const customerFields = await fields();
    await settled(tab);
    await tab.reload();
    await LogoutPage.booted(tab);
    const refreshed = { files: await tab.evaluate(() => state.images.map((image) => image.name)), fields: await fields(), dialog: await dialog(), found: await found() };
    return { ok: dashboard.view === "dashboard" && !dashboard.quote && !dashboard.files && !dashboard.dialog && !dashboard.found.length
      && !upload.files && !upload.notes && !upload.waiting && !upload.found.length && !customerFields.length
      && refreshed.files.join() === "own-render.png" && !refreshed.fields.length && !refreshed.dialog && !refreshed.found.length,
    detail: { dashboard, upload, customerFields, refreshed } };
  });
}

try {
  await run.start({ ...reply(), basis_chat_reply: true }, { storage: only === "freshTab" ? "sqlite" : "file" });
  if (only === "freshTab") await run.seedDatabase();
  for (const [name, checks] of Object.entries(parts)) if (only === name || (!Object.hasOwn(parts, only) && name !== "freshTab")) await checks();
  result.saves = run.saves.totals();
  if (failed.length) throw new Error("signed-out-elsewhere checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
