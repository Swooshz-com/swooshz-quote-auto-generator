// What staff made never goes away, or out of reach, without a word (#209): a new quote left by Back to Dashboard or the
// app's name, or in a tab since closed; a Re message typed but not sent; something half done in Settings or in another
// window at Logout. Logout's own cases are in playwright-logout-keeps-work.mjs.
// Each part has a server and a browser of its own: node scripts/playwright-leaving-asks-first.mjs <part> [piece of a check's name].
// Synthetic data and the mock AI only, no paid AI. Every check of the part runs and is reported, so a failure lists them all.
import { AnalysisCases, reply, settled } from "./lib/analysis-cases.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("leaving-asks-first");
const cases = new AnalysisCases(run, process.argv[3] || "");
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const DETAILS = "Made-up booth, 6 m x 6 m, one counter";
const LAST_CHANGES = "Your last changes to this quote are not saved and will be lost.";
const NEW_QUOTE = "A new quote is first saved on the Customer step.";
const RE_MESSAGE = "Your Re message is not sent and will be lost.";
const OTHER_TAB = "Work in another tab is not saved and may be lost.";
const FINISH_THERE = "Finish or save it in that tab first.";
const LEFT = "This new quote was left in another tab.";
const EMPTY_NEXT = `${LEFT} To start an empty one, press Dashboard, then New Quote.`;
const ANOTHER_NEXT = `${LEFT} Another new quote left the same way opens at the next New Quote.`;
const DASHBOARD = "#backToDashboardButton";
const APP_NAME = "#topbarBrandButton";

const upload = async (page, name = "new-render.png") => page.locator("#imageInput").setInputFiles({ name, mimeType: "image/png", buffer: await run.png(page, 640, 480) });
const filesShown = (page, count) => page.locator("#fileList .file-item").nth(count - 1).waitFor({ state: "visible", timeout: 30000 });
// Presses New Quote, which loads the page again when it opens a quote left in another tab.
const newQuote = async (page) => {
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible" });
  await LogoutPage.booted(page);
};
// A new quote with a picture and Known details, still on Upload.
const newQuoteWithWork = async (page, details = DETAILS) => {
  await newQuote(page);
  await upload(page);
  await filesShown(page, 1);
  await page.locator("#knownDetails").fill(details);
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

  // Saved on Customer, then its only picture taken out: Dashboard deletes such a quote, so any typed box of Customer is asked about.
  for (const [name, box, typed] of [["aTypedCustomerWithoutPicturesIsAskedAbout", "#clientNameEditor", "Synthetic Customer Pte Ltd"],
    ["aTypedTitleWithoutPicturesIsAskedAbout", "#projectTitleEditor", "Synthetic Launch Booth"], ["nothingTypedWithoutPicturesJustLeaves", "", ""]]) {
    await testCase(name, async (page) => {
      await newQuote(page);
      await upload(page);
      await filesShown(page, 1);
      await page.locator("#sideNextButton").click();
      await page.locator("#customerDetailsPanel").waitFor({ state: "visible" });
      if (box) await page.locator(box).fill(typed);
      await settled(page);
      const id = await page.evaluate(() => state.quoteSessionId);
      const listed = () => page.evaluate((quote) => state.quoteSessions.some((entry) => entry.session_id === quote), id);
      await run.openPanel(page, "images");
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
    const asked = await logout.press();
    await logout.cancel();
    const opened = await opensLeftQuote(page);
    if (!holds(opened)) return { ok: false, detail: { besideOpenTab, asked, opened } };
    await leaveBy(page, DASHBOARD);
    await leaveAnyway(page);
    const after = await opensLeftQuote(page);
    return { ok: isEmpty(besideOpenTab) && !besideOpenTab.said && logout.asks(asked, OTHER_TAB, `${FINISH_THERE} If that tab is closed, press New Quote on the Dashboard: it opens again.`)
      && opened.said === EMPTY_NEXT && isEmpty(after) && !after.said, detail: { besideOpenTab, asked, opened, after } };
  }, { expectedStarts: 0 });

  // The line promises an empty quote only when no other one waits.
  await testCase("twoClosedTabsOpenOneAfterTheOther", async (page) => {
    // Both are open before either is closed: a tab opened after the first one would take its quote over.
    const tabs = [await LogoutPage.otherWindow(run, page), await LogoutPage.otherWindow(run, page)];
    await newQuoteWithWork(tabs[0], "Made-up first booth");
    await newQuoteWithWork(tabs[1], "Made-up second booth");
    for (const tab of tabs) await closeTab(tab);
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
    // The line belongs to Upload: it goes as staff go on.
    await page.locator("#sideNextButton").click();
    await page.locator("#customerDetailsPanel").waitFor({ state: "visible" });
    const onCustomer = await popup(page);
    await settled(page);
    await leaveBy(page, DASHBOARD);
    const keptAfter31Days = await reopenAfter(await leftInAClosedTab(page), 31 * 24);
    const after = await opensLeftQuote(page);
    return { ok: keptAfter25Hours && opened.said === EMPTY_NEXT && !onCustomer && !keptAfter31Days && isEmpty(after) && !after.said,
      detail: { keptAfter25Hours, opened, onCustomer, keptAfter31Days, after } };
  }, { expectedStarts: 0 });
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
    const asked = await logout.press();
    if (!asked.signedOut) await logout.anyway();
    await page.waitForTimeout(1500);
    const kept = await reBox(page);
    return { ok: logout.asks(asked, OTHER_TAB, FINISH_THERE) && kept.open && kept.typed === "make it red", detail: { asked, kept } };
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

  // Settings covers the top bar, so Logout is reached by the keyboard. Once agreed, the browser does not ask again.
  await testCase("logoutAsksAboutUnsavedPricesInItsOwnWindow", async (page) => {
    const logout = new LogoutPage(page);
    const browserAsked = [];
    page.on("dialog", (dialog) => { browserAsked.push(dialog.type()); dialog.accept().catch(() => {}); });
    const press = async () => {
      await page.locator("#topbarLogoutLink").focus();
      await page.keyboard.press("Enter");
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
      const { entries } = await (await route.fetch()).json();
      return route.fulfill({ json: { entries: [{ date: "2099-01-01", title: "Synthetic newer update", points: ["Synthetic"] }, ...entries] } });
    });
    await page.reload();
    await LogoutPage.booted(page);
    const newer = await dot();
    return { ok: before === "true" && read === "false" && pressed.signedOut && !left.length && after === "false" && newer === "true", detail: { before, read, pressed, left, after, newer } };
  }, { expectedStarts: 0 });
}

const PARTS = { newQuotes: leavingNewQuotes, closedTabs, reMessages, settings: async () => { await settingsEdits(); await bell(); } };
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
