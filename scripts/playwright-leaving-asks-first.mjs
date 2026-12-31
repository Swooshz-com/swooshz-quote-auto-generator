// What staff made never goes away, or out of reach, without a word (#209): a new quote left by Back to Dashboard or the
// app's name, or in a tab since closed; a Re message typed but not sent; something half done in Settings or in another
// window at Logout. Logout's own cases are in playwright-logout-keeps-work.mjs.
// Each part has a server and a browser of its own: node scripts/playwright-leaving-asks-first.mjs <part> [piece of a check's name].
// Synthetic data and the mock AI only, no paid AI. Every check of the part runs and is reported, so a failure lists them all.
import path from "node:path";
import { signIn } from "./internal-password-browser-test.mjs";
import { AnalysisCases, reply, settled } from "./lib/analysis-cases.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("leaving-asks-first");
const cases = new AnalysisCases(run, process.argv[3] || "");
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const DETAILS = "Made-up booth, 6 m x 6 m, one counter";
const LAST_CHANGES = "Your last changes to this quote are not saved and will be lost.";
const NEW_QUOTE = "A new quote is first saved when you press Start Analysis on Upload.";
const RE_MESSAGE = "Your Re message is not sent and will be lost.";
const OTHER_TAB = "Work in another tab is not saved and may be lost.";
const FINISH_THERE = "Finish or save it in that tab first.";
const LEFT = "This new quote was left in another tab.";
const EMPTY_NEXT = `${LEFT} To start an empty one, press Dashboard, then New Quote.`;
const ANOTHER_NEXT = `${LEFT} Another new quote left the same way opens at the next New Quote.`;
const PICTURE_GONE = "Reference files from this quote are unavailable in this browser. Upload the reference images again before starting analysis.";
const DASHBOARD = "#backToDashboardButton";
const APP_NAME = "#topbarBrandButton";

const upload = async (page, name = "new-render.png", width = 640) => page.locator("#imageInput").setInputFiles({ name, mimeType: "image/png", buffer: await run.png(page, width, 480) });
const filesShown = (page, count) => page.locator("#fileList .file-item").nth(count - 1).waitFor({ state: "visible", timeout: 30000 });
// Presses New Quote, which loads the page again when it opens a quote left in another tab.
const newQuote = async (page) => {
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible" });
  await LogoutPage.booted(page);
};
// Every picture of the quote is in this browser's own store too: the page shows one before it is written there, and a browser
// that shuts in between keeps no picture (#390 row 41). Asked in a loop: waitForFunction takes an async answer for a yes.
const picturesKept = (page) => page.evaluate(async () => {
  const until = Date.now() + 30000;
  for (;;) {
    const kept = await loadSessionFileMap(state.images.map((image) => image.session_file_key));
    if (state.images.length && state.images.every((image) => kept.has(image.session_file_key))) return;
    if (Date.now() > until) throw new Error("a picture of the quote is not in the browser's store after 30 s");
    await new Promise((resolve) => { setTimeout(resolve, 50); });
  }
});
// A new quote with a picture and Known details, still on Upload. kept: false for a page whose picture is never written.
const newQuoteWithWork = async (page, details = DETAILS, { kept = true } = {}) => {
  await newQuote(page);
  await upload(page);
  await filesShown(page, 1);
  await page.locator("#knownDetails").fill(details);
  if (kept) await picturesKept(page);
};
const work = (page) => page.evaluate(() => ({ view: state.activeAppView, files: state.images.filter(referenceFileHasPayload).length, details: elements.knownDetails.value }));
const holds = (seen, details = DETAILS) => seen.view === "quote" && seen.files === 1 && seen.details === details;
const isEmpty = (seen, view = "quote") => seen.view === view && !seen.files && !seen.details;
const question = (page) => page.evaluate(() => (elements.resetDraftConfirmModal.hidden ? null : {
  eyebrow: elements.resetDraftConfirmEyebrow.textContent, title: elements.resetDraftConfirmTitle.textContent, loss: elements.resetDraftConfirmLoss.textContent,
  reason: elements.resetDraftConfirmDetail.hidden ? "" : elements.resetDraftConfirmDetail.textContent, button: elements.confirmResetDraftButton.textContent,
  pressable: !elements.confirmResetDraftButton.disabled }));
const asks = (seen, loss, reason) => seen?.eyebrow === "Back to Dashboard" && seen.title === "Leave and lose this work?" && seen.button === "Leave anyway"
  && seen.pressable && seen.loss === loss && seen.reason === reason;
const onDashboard = (page) => page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
// Presses the button and says what the page asked, or null once it left.
const leaveBy = async (page, button) => {
  await page.locator(button).click();
  await page.waitForFunction(() => !elements.resetDraftConfirmModal.hidden || (state.activeAppView === "dashboard" && !appIsBusy()), null, { timeout: 30000 });
  await page.waitForTimeout(300);
  return question(page);
};
const leaveAnyway = async (page) => {
  if (await question(page)) await page.locator("#confirmResetDraftButton").click();
  await onDashboard(page);
};
// Start Analysis saves the quote before it asks; Cancel leaves staff on Upload.
const savedOnUpload = async (page) => {
  await page.locator("#sideNextButton").click();
  await page.locator("#analysisConfirmCancelButton").click();
  await settled(page);
};
const popup = (page) => page.evaluate(() => (stepMessagePopup.isOpen() ? document.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim() : ""));

async function leavingNewQuotes() {
  for (const [name, button] of [["backToDashboardAsksAboutANewQuote", DASHBOARD], ["theAppsNameAsksAboutANewQuote", APP_NAME]]) {
    await testCase(name, async (page) => {
      await newQuote(page);
      const askedEmpty = await leaveBy(page, button);
      await newQuoteWithWork(page);
      const asked = await leaveBy(page, button);
      if (!asked) return { ok: false, detail: { asked, after: await work(page) } };
      await page.keyboard.press("Escape");
      const stayed = await work(page);
      const again = await leaveBy(page, button);
      await leaveAnyway(page);
      const left = await work(page);
      await newQuote(page);
      return { ok: !askedEmpty && asks(asked, LAST_CHANGES, NEW_QUOTE) && holds(stayed) && asks(again, LAST_CHANGES, NEW_QUOTE) && isEmpty(left, "dashboard")
        && isEmpty(await work(page)), detail: { askedEmpty, asked, stayed, again, left } };
    }, { expectedStarts: 0 });
  }

  await testCase("knownDetailsAloneAreAskedAbout", async (page) => {
    await newQuote(page);
    await page.locator("#knownDetails").fill(DETAILS);
    const asked = await leaveBy(page, DASHBOARD);
    return { ok: asks(asked, LAST_CHANGES, NEW_QUOTE) && (await work(page)).details === DETAILS, detail: { asked } };
  }, { expectedStarts: 0 });

  // Saved by Start Analysis, then its only picture taken out: Dashboard deletes such a quote, so typed Known details are asked about.
  for (const [name, box, typed] of [["typedDetailsWithoutPicturesAreAskedAbout", "#knownDetails", DETAILS], ["nothingTypedWithoutPicturesJustLeaves", "", ""]]) {
    await testCase(name, async (page) => {
      await newQuote(page);
      await upload(page);
      await filesShown(page, 1);
      if (box) await page.locator(box).fill(typed);
      await savedOnUpload(page);
      const id = await page.evaluate(() => state.quoteSessionId);
      const listed = () => page.evaluate((quote) => state.quoteSessions.some((entry) => entry.session_id === quote), id);
      await page.locator("#fileList [data-remove-image]").first().click();
      await settled(page);
      const asked = await leaveBy(page, DASHBOARD);
      if (!box || !asked) return { ok: !box && !asked, detail: { asked, listed: await listed() } };
      await page.locator("#cancelResetDraftButton").click();
      await upload(page);
      await filesShown(page, 1);
      const withPicture = await leaveBy(page, DASHBOARD);
      await page.waitForFunction((quote) => state.quoteSessions.some((entry) => entry.session_id === quote), id, { timeout: 15000 }).catch(() => {});
      return { ok: asks(asked, "This quote has no reference files and will be deleted.", "To keep it, press Cancel, then add a file on Upload.")
        && !withPicture && await listed(), detail: { asked, withPicture, listed: await listed() } };
    }, { expectedStarts: 0 });
  }
}

// Closed as staff close a tab, so the page may write its copy first. Says which tab it was.
const closeTab = async (page) => {
  const id = await page.evaluate(() => browserTabRecovery.id);
  const gone = page.waitForEvent("close", { timeout: 15000 });
  await page.close({ runBeforeUnload: true });
  await gone;
  // The browser lets go of the closed tab's lock a moment after the close event; until then its other windows take it for open.
  await page.context().pages().find((other) => other.url().startsWith(run.server.baseUrl))?.evaluate(async (tabId) => {
    const until = Date.now() + 15000;
    while (await openTabLock.isHeld(tabId)) {
      if (Date.now() > until) throw new Error("a closed tab still holds its lock after 15 s");
      await new Promise((resolve) => { setTimeout(resolve, 5); });
    }
  }, id);
  return id;
};
// A tab closed with a new quote still on Upload.
const leftInAClosedTab = async (page, details = DETAILS) => {
  const tab = await LogoutPage.otherWindow(run, page);
  await newQuoteWithWork(tab, details);
  return closeTab(tab);
};
// New Quote, up to the line that says where the quote comes from ("" when none comes).
const opensLeftQuote = async (page) => {
  await page.locator("#newQuoteButton").click();
  await page.waitForFunction(() => typeof elements !== "undefined" && typeof state !== "undefined" && !state.isBooting && !appIsBusy() && state.activeAppView === "quote", null, { timeout: 30000 });
  await page.waitForFunction(() => stepMessagePopup.isOpen(), null, { timeout: 3000 }).catch(() => {});
  return { ...await work(page), said: await popup(page) };
};

// A tab seen a moment ago may be one that loads again, so New Quote leaves its quote for the next press (TAB_JUST_SEEN_MS in
// app.js). Every tab but this one was last seen that much longer ago; newQuoteOpensTheOneAClosedTabLeft waits for real.
const JUST_SEEN_MS = 5000;
const sinceClosed = (page) => page.evaluate((ago) => {
  for (const key of Object.keys(localStorage)) {
    if (key.startsWith("swooshz_tab_seen_v1:") && !key.endsWith(browserTabRecovery.id)) localStorage.setItem(key, String(Number(localStorage.getItem(key)) - ago));
  }
}, JUST_SEEN_MS);

// The page's first writes to the browser's file store stop halfway, as when the computer sleeps; stop.end() is the browser
// giving them up, which by itself takes it a minute each. forGood: every write after them is given up too.
const stopWrites = async (page, { forGood = false } = {}) => {
  await page.evaluate((always) => {
    const { put } = IDBObjectStore.prototype;
    window.stoppedWrites = { count: 0, given: false };
    IDBObjectStore.prototype.put = function stopped(...args) {
      const request = put.apply(this, args);
      const { transaction } = request;
      // The page writes an added picture twice, once with the quote's copy and once on its own.
      if (stoppedWrites.count >= 2 && !always) return request;
      stoppedWrites.count += 1;
      const wait = () => { if (stoppedWrites.given) transaction.abort(); else this.count().onsuccess = wait; };
      wait();
      return request;
    };
  }, forGood);
  return {
    begun: () => page.waitForFunction(() => stoppedWrites.count > 0, null, { timeout: 30000 }),
    end: async () => {
      await page.evaluate(() => { stoppedWrites.given = true; });
      await page.waitForTimeout(1000);
      return page.evaluate(() => stoppedWrites.count);
    },
  };
};
// How many files the browser holds for all its windows, once the writes before this have ended.
const filesInBrowser = (page) => page.evaluate(async () => {
  const db = await openSessionFileDb();
  return new Promise((resolve, reject) => {
    const request = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readwrite").objectStore(QUOTE_SESSION_FILE_STORE_NAME).count();
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
});
const reopened = async (page) => {
  await page.reload();
  await LogoutPage.booted(page);
  await page.waitForFunction(() => stepMessagePopup.isOpen(), null, { timeout: 2000 }).catch(() => {});
  return { ...await work(page), said: await popup(page) };
};

async function lostPictures() {
  // A picture whose first save the browser gave up is saved once more, and no more than that (#732).
  await testCase("aPictureWhoseSaveWasGivenUpIsSavedAgain", async (page) => {
    await newQuote(page);
    const stop = await stopWrites(page);
    await upload(page);
    await filesShown(page, 1);
    await stop.begun();
    await stop.end();
    const kept = await filesInBrowser(page);
    const seen = await reopened(page);
    return { ok: kept === 1 && holds(seen, "") && !seen.said, detail: { kept, seen } };
  }, { expectedStarts: 0 });

  await testCase("aPictureTakenOutMeanwhileIsNotSavedAgain", async (page) => {
    await newQuote(page);
    const stop = await stopWrites(page);
    await upload(page);
    await filesShown(page, 1);
    await stop.begun();
    await page.locator("#fileList [data-remove-image]").first().click();
    await stop.end();
    const kept = await filesInBrowser(page);
    return { ok: kept === 0, detail: { kept } };
  }, { expectedStarts: 0 });

  // Another window signed this person out: its copy went, and its picture stays away as well.
  await testCase("aPictureIsNotSavedAgainAfterASignOut", async (page) => {
    await newQuote(page);
    const stop = await stopWrites(page);
    await upload(page);
    await filesShown(page, 1);
    await stop.begun();
    // What Logout there takes out of the browser at once; its own check is playwright-logout-keeps-work.mjs.
    await page.evaluate(() => browserTabRecovery.removeRecords(""));
    await stop.end();
    const kept = await filesInBrowser(page);
    return { ok: kept === 0, detail: { kept } };
  }, { expectedStarts: 0 });

  await testCase("aSecondSaveGivenUpTooIsTheLast", async (page) => {
    await newQuote(page);
    const stop = await stopWrites(page, { forGood: true });
    await upload(page);
    await filesShown(page, 1);
    await stop.begun();
    const writes = await stop.end();
    const kept = await filesInBrowser(page);
    const seen = await reopened(page);
    return { ok: writes === 4 && kept === 0 && seen.files === 0 && seen.said === PICTURE_GONE, detail: { writes, kept, seen } };
  }, { expectedStarts: 0 });

  // Staff add a second picture to a saved quote, and the window goes before the browser or the server has it (#390).
  await testCase("aSavedQuoteThatLostAPictureSaysSo", async (page) => {
    const tab = await LogoutPage.otherWindow(run, page);
    await newQuoteWithWork(tab);
    await savedOnUpload(tab);
    const id = await tab.evaluate(() => state.quoteSessionId);
    // In the page itself: a route of the test browser lets the save through that a closing window sends.
    await tab.evaluate(() => {
      const { fetch } = window;
      window.fetch = (url, options = {}) => (options.method === "POST" ? Promise.reject(new TypeError("Failed to fetch")) : fetch(url, options));
      persistSessionFiles = () => new Promise(() => {});
    });
    await upload(tab, "second-render.png", 500);
    await filesShown(tab, 2);
    await tab.waitForFunction(() => recoveryRecordIsUnsaved(safeSessionJson()), null, { timeout: 15000 });
    await closeTab(tab);
    await sinceClosed(page);
    const open = async () => {
      await run.openDashboardQuote(page, id);
      await page.waitForFunction(() => stepMessagePopup.isOpen(), null, { timeout: 2000 }).catch(() => {});
      return { ...await work(page), named: await page.evaluate(() => state.images.length), said: await popup(page) };
    };
    const toDashboard = async () => { await settled(page); await leaveBy(page, DASHBOARD); await onDashboard(page); };
    await page.reload();
    await LogoutPage.booted(page);
    const seen = { overTheClosedTab: await open() };
    await toDashboard();
    seen.again = await open();
    seen.refreshed = await reopened(page);
    const quote = `**/api/quote-sessions/${id}`;
    await page.route(quote, (route) => (route.request().method() === "GET" ? route.abort() : route.continue()));
    seen.noAnswer = await reopened(page);
    await page.unroute(quote);
    await toDashboard();
    // As for a colleague's quote, which staff may only read.
    await page.route(quote, async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      if (body.quote_session) body.quote_session.view_only = true;
      await route.fulfill({ response, json: body });
    });
    seen.viewOnly = { ...await open(), readOnly: await page.evaluate(() => state.quoteViewOnly) };
    await page.unroute(quote);
    await toDashboard();
    await open();
    await upload(page, "second-render.png", 500);
    await page.waitForFunction(() => state.images.every(referenceFileHasPayload), null, { timeout: 15000 });
    await toDashboard();
    seen.addedAgain = await open();
    const lost = (one) => one.files === 1 && one.named !== 1;
    return { ok: lost(seen.overTheClosedTab) && seen.overTheClosedTab.said === PICTURE_GONE && lost(seen.again) && seen.again.said === PICTURE_GONE
      && seen.refreshed.said === PICTURE_GONE && seen.noAnswer.files === 1 && !seen.noAnswer.said
      && lost(seen.viewOnly) && seen.viewOnly.readOnly && !seen.viewOnly.said && seen.addedAgain.files === 2 && !seen.addedAgain.said, detail: seen };
  }, { expectedStarts: 0 });
}

async function closedTabs() {
  // On no Dashboard, and its tab is gone: Logout says where it is, and New Quote opens it again, once.
  await testCase("newQuoteOpensTheOneAClosedTabLeft", async (page) => {
    const closed = await LogoutPage.otherWindow(run, page);
    const logout = new LogoutPage(page);
    await newQuoteWithWork(closed);
    // While its tab is open, New Quote elsewhere starts an empty one.
    const besideOpenTab = await opensLeftQuote(page);
    await leaveBy(page, DASHBOARD);
    await closeTab(closed);
    const rightAway = await opensLeftQuote(page);
    await leaveBy(page, DASHBOARD);
    const asked = await logout.press();
    await logout.cancel();
    await page.waitForTimeout(JUST_SEEN_MS);
    const opened = await opensLeftQuote(page);
    if (!holds(opened)) return { ok: false, detail: { besideOpenTab, rightAway, asked, opened } };
    await leaveBy(page, DASHBOARD);
    await leaveAnyway(page);
    const after = await opensLeftQuote(page);
    return { ok: isEmpty(besideOpenTab) && !besideOpenTab.said && isEmpty(rightAway) && !rightAway.said && logout.asks(asked, OTHER_TAB, `${FINISH_THERE} If that tab is closed, press New Quote on the Dashboard: it opens again.`)
      && opened.said === EMPTY_NEXT && isEmpty(after) && !after.said, detail: { besideOpenTab, rightAway, asked, opened, after } };
  }, { expectedStarts: 0 });

  // The line promises an empty quote only when no other one waits.
  await testCase("twoClosedTabsOpenOneAfterTheOther", async (page) => {
    // Both are open before either is closed: a tab opened after the first one would take its quote over.
    const tabs = [await LogoutPage.otherWindow(run, page), await LogoutPage.otherWindow(run, page)];
    await newQuoteWithWork(tabs[0], "Made-up first booth");
    await newQuoteWithWork(tabs[1], "Made-up second booth");
    for (const tab of tabs) await closeTab(tab);
    await sinceClosed(page);
    const seen = [];
    for (let press = 0; press < 3; press += 1) {
      seen.push(await opensLeftQuote(page));
      await leaveBy(page, DASHBOARD);
      await leaveAnyway(page);
    }
    return { ok: holds(seen[0], "Made-up second booth") && seen[0].said === ANOTHER_NEXT && holds(seen[1], "Made-up first booth") && seen[1].said === EMPTY_NEXT
      && isEmpty(seen[2]) && !seen[2].said, detail: { seen } };
  }, { expectedStarts: 0 });

  // Opening any tab clears what was not seen for a day; the only copy of a new quote stays for 30.
  await testCase("aLeftQuoteIsKeptFor30Days", async (page) => {
    const reopenAfter = async (id, hours) => {
      await page.evaluate(([tab, away]) => localStorage.setItem(`swooshz_tab_seen_v1:${tab}`, String(Date.now() - away * 3600000)), [id, hours]);
      await page.reload();
      await LogoutPage.booted(page);
      await page.waitForTimeout(1500);
      return page.evaluate((tab) => localStorage.getItem(`swooshz_quote_session_v2:${tab}`) !== null, id);
    };
    const keptAfter25Hours = await reopenAfter(await leftInAClosedTab(page), 25);
    const opened = await opensLeftQuote(page);
    if (!holds(opened)) return { ok: false, detail: { keptAfter25Hours, opened } };
    // The line belongs to a quote saved nowhere: it goes as staff go on.
    await savedOnUpload(page);
    const onceSaved = await popup(page);
    await leaveBy(page, DASHBOARD);
    const keptAfter31Days = await reopenAfter(await leftInAClosedTab(page), 31 * 24);
    const after = await opensLeftQuote(page);
    return { ok: keptAfter25Hours && opened.said === EMPTY_NEXT && !onceSaved && !keptAfter31Days && isEmpty(after) && !after.said,
      detail: { keptAfter25Hours, opened, onceSaved, keptAfter31Days, after } };
  }, { expectedStarts: 0 });

  // The whole browser shut with the quote in its tab, and opened again on the same profile.
  await testCase("aQuoteLeftInAShutBrowserOpensAgain", async (page) => {
    const profile = path.join(run.runRoot, "shut-browser");
    const openBrowser = async () => {
      const browser = await page.context().browser().browserType().launchPersistentContext(profile, { headless: true });
      const tab = await browser.newPage();
      await signIn(tab, run.server.baseUrl);
      await LogoutPage.booted(tab);
      return { browser, tab };
    };
    const first = await openBrowser();
    try {
      await newQuoteWithWork(first.tab);
      // A browser that shuts lets each page unload first; Playwright's own close does not.
      await closeTab(first.tab);
    } finally {
      await first.browser.close();
    }
    const again = await openBrowser();
    try {
      await sinceClosed(again.tab);
      const opened = await opensLeftQuote(again.tab);
      return { ok: holds(opened) && opened.said === EMPTY_NEXT, detail: { opened } };
    } finally {
      await again.browser.close();
    }
  }, { expectedStarts: 0 });

  // The window goes before its picture is in the browser's store: its quote says so when it opens again, in that window and
  // in another, and the same file added again is the picture it names.
  await testCase("aPictureNotKeptInTimeIsSaidToBeGone", async (page) => {
    const tab = await LogoutPage.otherWindow(run, page);
    await tab.evaluate(() => { persistSessionFiles = () => new Promise(() => {}); });
    await newQuoteWithWork(tab, DETAILS, { kept: false });
    await tab.reload();
    await LogoutPage.booted(tab);
    await tab.waitForFunction(() => stepMessagePopup.isOpen(), null, { timeout: 3000 }).catch(() => {});
    const refreshed = { ...await work(tab), said: await popup(tab) };
    await closeTab(tab);
    await sinceClosed(page);
    const opened = await opensLeftQuote(page);
    await upload(page);
    await page.waitForFunction(() => state.images.some(referenceFileHasPayload), null, { timeout: 15000 });
    const added = await work(page);
    const isGone = (seen) => seen.view === "quote" && seen.files === 0 && seen.details === DETAILS;
    return { ok: isGone(refreshed) && refreshed.said === PICTURE_GONE && isGone(opened) && opened.said === `${EMPTY_NEXT} ${PICTURE_GONE}` && holds(added),
      detail: { refreshed, opened, added } };
  }, { expectedStarts: 0 });
}

// A browser without locks cannot tell a closed tab from a silent one, so New Quote starts an empty quote, nothing says that it
// opens the left one, and the copy stays.
async function withoutLocks() {
  await testCase("aBrowserWithoutLocksStartsAnEmptyQuote", async (page) => {
    await page.context().addInitScript(() => Object.defineProperty(Navigator.prototype, "locks", { value: undefined }));
    await page.reload();
    await LogoutPage.booted(page);
    const id = await leftInAClosedTab(page);
    await sinceClosed(page);
    const opened = await opensLeftQuote(page);
    await leaveBy(page, DASHBOARD);
    const logout = new LogoutPage(page);
    const asked = await logout.press();
    await logout.cancel();
    const kept = await page.evaluate((tab) => localStorage.getItem(`swooshz_quote_session_v2:${tab}`) !== null, id);
    return { ok: isEmpty(opened) && !opened.said && logout.asks(asked, OTHER_TAB, FINISH_THERE) && kept, detail: { opened, asked, kept } };
  }, { expectedStarts: 0 });
}

// Photos as a camera makes them, so the page is busy while it reads them.
const cameraPhoto = async (page, seed) => {
  const data = await page.evaluate((start) => {
    const canvas = Object.assign(document.createElement("canvas"), { width: 4000, height: 3000 });
    const context = canvas.getContext("2d");
    const image = context.createImageData(canvas.width, canvas.height);
    let value = start;
    for (let index = 0; index < image.data.length; index += 4) {
      value = (value * 1103515245 + 12345) & 0x7fffffff;
      image.data.set([value >> 23, value >> 21, value >> 19, 255], index);
    }
    context.putImageData(image, 0, 0);
    return canvas.toDataURL("image/jpeg", 0.85).split(",")[1];
  }, seed);
  return { name: `photo-${seed}.jpg`, mimeType: "image/jpeg", buffer: Buffer.from(data, "base64") };
};
// Nothing in the page runs until it is woken, as in a tab the browser put to sleep.
const putToSleep = async (page) => {
  const session = await page.context().newCDPSession(page);
  await session.send("Debugger.enable");
  const paused = new Promise((resolve) => { session.once("Debugger.paused", resolve); });
  // It stops once its writes to the browser's file store are done: a write left half-way holds the store from every other
  // window, up to a minute.
  const asleep = page.evaluate(async () => {
    const db = await openSessionFileDb();
    await new Promise((resolve) => {
      db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readwrite").oncomplete = () => {
        debugger;
        resolve();
      };
    });
  });
  await paused;
  return async () => { await session.send("Debugger.resume"); await asleep; await session.send("Debugger.disable"); };
};

// A window that cannot answer just then is open all the same: New Quote in another window starts an empty quote, and the
// first window keeps its own, its picture included, also after a refresh.
async function openTabs() {
  const keepsItsQuote = (name, whileSilent) => testCase(name, async (page) => {
    const first = await LogoutPage.otherWindow(run, page);
    await newQuoteWithWork(first);
    await settled(first);
    await first.waitForTimeout(500);
    let taken = null;
    const files = await whileSilent(first, page, async () => {
      taken = await opensLeftQuote(page);
    }) || 1;
    const kept = await work(first);
    await first.reload();
    await LogoutPage.booted(first);
    await first.waitForTimeout(500);
    const refreshed = await work(first);
    const whole = (seen) => seen.view === "quote" && seen.files === files && seen.details === DETAILS;
    return { ok: isEmpty(taken) && !taken.said && whole(kept) && whole(refreshed), detail: { taken, kept, refreshed } };
  }, { expectedStarts: 0 });

  // The page's own script is slow to load, then every script: nothing in the window runs until then.
  for (const [name, slow] of [["aRefreshedWindowKeepsItsQuote", "**/static/app.js*"], ["aRefreshedWindowOnASlowLineKeepsItsQuote", "**/static/*.js*"]]) {
    await keepsItsQuote(name, async (first, page, press) => {
      await first.route(slow, async (route) => { await new Promise((resolve) => { setTimeout(resolve, 2500); }); await route.continue(); });
      await first.reload({ waitUntil: "commit" });
      await page.waitForTimeout(300);
      await press();
      await first.unroute(slow);
      await LogoutPage.booted(first);
    });
  }

  await keepsItsQuote("aWindowBusyWithPhotosKeepsItsQuote", async (first, page, press) => {
    const photos = [await cameraPhoto(page, 7), await cameraPhoto(page, 8), await cameraPhoto(page, 9)];
    const adding = first.locator("#imageInput").setInputFiles(photos);
    await page.waitForTimeout(600);
    await press();
    await adding;
    await filesShown(first, photos.length + 1);
    await settled(first);
    await first.waitForTimeout(700);
    return photos.length + 1;
  });

  await keepsItsQuote("aSleepingWindowKeepsItsQuote", async (first, page, press) => {
    const wake = await putToSleep(first);
    await page.waitForTimeout(300);
    await press();
    await wake();
  });

  // Modify quote beside a sleeping window is as beside any open one: the quote as it was saved, and the window keeps its change.
  await testCase("modifyQuoteLeavesASleepingWindowsChange", async (page) => {
    const first = await LogoutPage.otherWindow(run, page);
    await newQuoteWithWork(first, "Synthetic saved details");
    await savedOnUpload(first);
    await first.waitForFunction(() => !recoveryRecordIsUnsaved(safeSessionJson()), null, { timeout: 15000 });
    const id = await first.evaluate(() => state.quoteSessionId);
    await first.route("**/api/quote-sessions*", (route) => (route.request().method() === "POST" ? route.abort() : route.continue()));
    await first.locator("#knownDetails").fill("Synthetic changed details");
    await first.waitForFunction(() => recoveryRecordIsUnsaved(safeSessionJson()), null, { timeout: 15000 });
    const wake = await putToSleep(first);
    await page.reload();
    await LogoutPage.booted(page);
    await run.openDashboardQuote(page, id);
    const opened = await page.locator("#knownDetails").inputValue();
    await wake();
    const kept = await first.locator("#knownDetails").inputValue();
    return { ok: opened === "Synthetic saved details" && kept === "Synthetic changed details", detail: { opened, kept, copies: await first.evaluate(() => Boolean(safeSessionJson())) } };
  }, { expectedStarts: 0 });

  // The sign-in ended and the window waits on the sign-in page; the same person signs in again in the other one.
  await testCase("aWindowOnTheSignInPageKeepsItsQuote", async (page) => {
    const first = await LogoutPage.otherWindow(run, page);
    await newQuoteWithWork(first);
    await settled(first);
    await first.waitForTimeout(500);
    await page.context().clearCookies();
    await first.reload();
    const waits = await first.locator("#authPageTitle").innerText();
    await signIn(page, run.server.baseUrl);
    await LogoutPage.booted(page);
    await sinceClosed(page);
    const taken = await opensLeftQuote(page);
    await first.goto(run.server.baseUrl);
    await LogoutPage.booted(first);
    await first.waitForTimeout(500);
    const kept = await work(first);
    return { ok: waits === "Sign in required" && isEmpty(taken) && !taken.said && holds(kept), detail: { waits, taken, kept } };
  }, { expectedStarts: 0 });

  // Two windows press New Quote together: one opens the left quote, whole, and the other an empty one.
  for (const [name, apart] of [["twoPressesTogetherOpenItOnce", 0], ["aPressRightAfterAnotherOpensItOnce", 30], ["aPressWhileTheOtherLoadsOpensItOnce", 700]]) {
    await testCase(name, async (page) => {
      const other = await LogoutPage.otherWindow(run, page);
      await leftInAClosedTab(page);
      await sinceClosed(page);
      const seen = await Promise.all([page, other].map(async (tab, index) => {
        await tab.waitForTimeout(index * apart);
        return opensLeftQuote(tab).catch(async () => ({ ...await work(tab), said: "" }));
      }));
      const opened = seen.filter((one) => holds(one) && one.said === EMPTY_NEXT);
      return { ok: opened.length === 1 && seen.filter((one) => isEmpty(one) && !one.said).length === 1, detail: { seen } };
    }, { expectedStarts: 0 });
  }
  await withoutLocks();
}

const openRe = async (page, words = "make it red") => {
  await run.openPanel(page, "basis");
  await page.locator("#basisReviewSurface [data-revise-section]").first().click();
  await page.locator("#basisChatOverlay.is-open").waitFor({ state: "visible", timeout: 15000 });
  if (words) await page.locator("#basisChatPrompt").fill(words);
};
const reBox = (page) => page.evaluate(() => ({ open: !elements.basisChatOverlay.hidden, typed: elements.basisChatPrompt.value }));
const reachesSignIn = (page) => page.waitForURL((url) => ["/login", "/signed-out"].includes(url.pathname), { timeout: 15000 }).then(() => new URL(page.url()).pathname, () => "");
// The sign-in ends without the page hearing of it.
const endSignIn = (page) => page.evaluate(() => fetch("/logout", { method: "POST", headers: { [state.csrfHeaderName]: state.csrfToken } }).then((response) => response.status));

async function reMessages() {
  // The box closed with X opens empty again, so nothing in it holds the page back once the sign-in has ended.
  await testCase("aReBoxClosedWithXHoldsNothing", async (page) => {
    await cases.quoteReady(page);
    const other = await LogoutPage.otherWindow(run, page);
    const logout = new LogoutPage(other);
    await openRe(page);
    await page.locator("#basisChatCloseButton").click();
    const pressed = await logout.press();
    const heard = pressed.signedOut ? await reachesSignIn(page) : "";
    await logout.signInAgain(run.server.baseUrl);
    await page.goto(run.server.baseUrl);
    await LogoutPage.booted(page);
    await other.close();
    await run.openDashboardQuote(page, await page.evaluate(() => state.quoteSessions[0].session_id));
    await openRe(page);
    await page.locator("#basisChatCloseButton").click();
    await endSignIn(page);
    await run.openPanel(page, "customer").catch(() => {});
    await page.locator(DASHBOARD).click({ timeout: 5000 }).catch(() => {});
    const ended = await reachesSignIn(page);
    return { ok: pressed.signedOut && heard === "/signed-out" && ended === "/login", detail: { pressed, heard, ended, said: ended ? "" : await popup(page) } };
  });

  // A message still open in its box: Logout elsewhere asks about it, and its window stays open.
  await testCase("aReMessageInItsOpenBoxIsAskedAboutElsewhere", async (page) => {
    await cases.quoteReady(page);
    const other = await LogoutPage.otherWindow(run, page);
    const logout = new LogoutPage(other);
    await openRe(page);
    // From the first save after the typing on, the tab's own copy has the message, so Modify quote can bring it back.
    await page.evaluate(() => saveSessionState());
    await page.waitForFunction(() => recoveryReMessage(safeSessionJson() || {})?.text === "make it red", null, { timeout: 15000 });
    const asked = await logout.press();
    if (!asked.signedOut) await logout.anyway();
    await page.waitForTimeout(1500);
    const kept = await reBox(page);
    return { ok: logout.asks(asked, OTHER_TAB, `${FINISH_THERE} If that tab is closed, press Modify quote on its quote in the Dashboard.`) && kept.open && kept.typed === "make it red", detail: { asked, kept } };
  });

  // This window's own message is this window's: with nothing half done in the other one, only it is named.
  await testCase("anIdleSecondWindowIsNotNamed", async (page) => {
    await cases.quoteReady(page);
    const other = await LogoutPage.otherWindow(run, page);
    const logout = new LogoutPage(page);
    await openRe(page);
    const asked = await logout.press();
    await other.close();
    return { ok: logout.asks(asked, RE_MESSAGE) && asked.reason === "", detail: { asked } };
  });

  await testCase("dashboardAsksAboutAReMessage", async (page) => {
    await cases.quoteReady(page);
    const id = await page.evaluate(() => state.quoteSessionId);
    await openRe(page);
    const asked = await leaveBy(page, DASHBOARD);
    if (!asked) return { ok: false, detail: { asked, box: await reBox(page) } };
    await page.keyboard.press("Escape");
    const stayed = { ...await reBox(page), view: (await work(page)).view };
    const again = await leaveBy(page, APP_NAME);
    await leaveAnyway(page);
    const left = await reBox(page);
    // An open box with nothing typed asks nothing, and does not stay over the list.
    await run.openDashboardQuote(page, id);
    await openRe(page, "");
    const askedEmpty = await leaveBy(page, DASHBOARD);
    return { ok: asks(asked, RE_MESSAGE, "") && stayed.open && stayed.typed === "make it red" && stayed.view === "quote" && asks(again, RE_MESSAGE, "") && !left.open
      && !askedEmpty && !(await reBox(page)).open, detail: { asked, stayed, again, left, askedEmpty } };
  });
}

// Settings with a price list row changed and not saved.
const changePrices = async (page) => {
  await page.locator("#settingsButton").click();
  await page.waitForFunction(() => state.editingPricingReferenceId && state.pendingPricingReference?.items?.length && !pricingReferenceOperationBusy(), null, { timeout: 30000 });
  await page.locator("[data-pricing-reference-table-open]").first().click();
  await page.locator('#pricingReferenceTableBody tr[data-preview-row] [data-preview-field="description"]').first().fill("Synthetic changed carpet");
  await page.locator("#pricingReferenceTableOverlay .primary-button[data-pricing-reference-table-close]").click();
};
const pricesAreChanged = (page) => page.evaluate(() => pricingReferenceShouldWarnBeforeUnload());

async function settingsEdits() {
  // Prices changed in Settings are in no copy this browser keeps: the window that holds them is asked.
  await testCase("logoutAsksAboutUnsavedPricesInAnotherWindow", async (page) => {
    const settings = await LogoutPage.otherWindow(run, page);
    const logout = new LogoutPage(page);
    await changePrices(settings);
    const changed = await pricesAreChanged(settings);
    const asked = await logout.press();
    if (asked.signedOut) return { ok: false, detail: { changed, asked } };
    await logout.cancel();
    const kept = await pricesAreChanged(settings);
    await settings.close();
    const alone = await logout.press();
    return { ok: changed && logout.asks(asked, OTHER_TAB, FINISH_THERE) && kept && alone.signedOut, detail: { changed, asked, kept, alone } };
  }, { expectedStarts: 0 });

  // Settings covers the top bar: no key acts on Logout behind it (#443 row 25), but voice control and screen readers still
  // press it there. Once agreed, the browser does not ask again.
  await testCase("logoutAsksAboutUnsavedPricesInItsOwnWindow", async (page) => {
    const logout = new LogoutPage(page);
    const browserAsked = [];
    page.on("dialog", (dialog) => { browserAsked.push(dialog.type()); dialog.accept().catch(() => {}); });
    const press = async () => {
      await page.locator("#topbarLogoutLink").evaluate((link) => link.click());
      await page.waitForFunction(() => typeof elements === "undefined" || !elements.resetDraftConfirmModal.hidden, null, { timeout: 15000 }).catch(() => {});
      return page.evaluate(() => (typeof elements === "undefined" || elements.resetDraftConfirmModal.hidden ? null : {
        title: elements.resetDraftConfirmTitle.textContent, loss: elements.resetDraftConfirmLoss.textContent, reason: elements.resetDraftConfirmDetail.textContent }));
    };
    await changePrices(page);
    const asked = await press();
    if (!asked) return { ok: false, detail: { asked, browserAsked, url: page.url() } };
    await logout.cancel();
    const kept = await pricesAreChanged(page);
    await press();
    await logout.anyway();
    return { ok: asked.title === "Log out and lose this work?" && asked.loss === "Your changes in Settings are not saved and will be lost."
      && asked.reason === "To keep them, press Cancel, then save them in Settings." && kept && !browserAsked.length, detail: { asked, kept, browserAsked } };
  }, { expectedStarts: 0 });
}

async function bell() {
  // The dot is about this browser: what it has shown stays shown after Logout, until there is a newer update.
  await testCase("theBellStaysReadAfterLogout", async (page) => {
    const logout = new LogoutPage(page);
    const dot = () => page.waitForFunction(() => whatsNewPanel.status === "ready", null, { timeout: 20000 }).then(() => page.evaluate(() => whatsNewPanel.nodes.anchor.dataset.unseen));
    const before = await dot();
    await page.locator("#whatsNewButton").click();
    await page.keyboard.press("Escape");
    const read = await dot();
    const pressed = await logout.press();
    const left = await logout.leftBehind();
    await logout.signInAgain(run.server.baseUrl);
    const after = await dot();
    await page.route("**/api/whats-new", async (route) => {
      const { updates } = await (await route.fetch()).json();
      const places = [{ id: "everywhere", name: "Everywhere", changes: [{ text: "Synthetic newer change", note: "", before: "" }] }];
      return route.fulfill({ json: { latest: { date: "2099-01-01", places }, updates: [{ date: "2099-01-01", changes: 1 }, ...updates] } });
    });
    await page.reload();
    await LogoutPage.booted(page);
    const newer = await dot();
    return { ok: before === "true" && read === "false" && pressed.signedOut && !left.length && after === "false" && newer === "true", detail: { before, read, pressed, left, after, newer } };
  }, { expectedStarts: 0 });
}

const PARTS = { newQuotes: leavingNewQuotes, closedTabs, lostPictures, openTabs, reMessages, settings: async () => { await settingsEdits(); await bell(); } };
try {
  const part = PARTS[process.argv[2]];
  if (!part) throw new Error("no such part: " + process.argv[2]);
  await run.start(reply());
  await part();
  if (failed.length) throw new Error("leaving checks failed: " + JSON.stringify(failed, null, 1));
  if (!Object.keys(result.checks).length) throw new Error("no such check: " + process.argv[3]);
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
