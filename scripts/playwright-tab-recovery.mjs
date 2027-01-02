// Tabs in one browser (#209 row 4): each tab keeps its own browser copy of its quote. A new or duplicated tab opens
// the Dashboard; refreshing a tab brings back only that tab's quote and files; a newer copy on the server replaces an
// unchanged tab's copy on refresh (also after the tab's own save: a step tab, Next on Quote Basis, an Output edit or a
// reference price), while a tab with changes the server never got keeps
// them and says "Quote not saved";
// a copy saved by the earlier build is adopted once (a held one opens with the dialog); Logout leaves nothing behind.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { signIn } from "./internal-password-browser-test.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";
import fs from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

const run = new SyntheticQuoteRun("tab-recovery");
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const lines = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos" },
].map((line) => ({ ...line, keyword: slug(line.section) + "-" + slug(line.text.replace(/^(?:sqm|nos\.) /, "")) }));
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(lines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };

const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};
// One scenario's failure (a wait that times out on the old build) is recorded and the next scenario still runs.
// usage: node scripts/playwright-tab-recovery.mjs [<step>]
const scenarioStep = async (name, body) => {
  if (process.argv[2] && process.argv[2] !== name) return;
  try { await body(); } catch (error) { check(name, false, String(error?.message || error).slice(0, 600)); }
};

const booted = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy()
  && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise,
  null, { timeout: 60000 });
const view = (page) => page.evaluate(() => ({
  view: state.activeAppView, quote: state.quoteSessionId || "", version: state.pricingDraftVersion,
  files: state.images.length, filePayloads: state.images.filter((image) => referenceFileHasPayload(image)).length,
  tags: Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines || []).map((line) => [line.id, normalizeBasisTag(line.tag)])),
}));
const dialogTitle = (page) => page.evaluate(() => {
  const modal = document.querySelector("#excelGeneratingModal");
  return modal && !modal.hidden && modal.classList.contains("is-open") ? document.querySelector("#excelGeneratingTitle").innerText.trim() : "";
});
const reload = async (page) => {
  await page.reload();
  await booted(page);
};
const openTab = async (context, { sessionStorageCopy = null } = {}) => {
  const page = await context.newPage();
  page.on("pageerror", (error) => run.pageErrors.push(error.message));
  // A browser's "Duplicate tab" copies the tab's sessionStorage into the new tab before its page runs.
  if (sessionStorageCopy) {
    await page.addInitScript((entries) => {
      if (window.sessionStorage.length) return;
      for (const [key, value] of entries) window.sessionStorage.setItem(key, value);
    }, sessionStorageCopy);
  }
  await page.goto(run.server.baseUrl + "/");
  await booted(page);
  return page;
};
const toDashboard = async (page) => {
  if (await page.evaluate(() => state.activeAppView) === "dashboard") return;
  await idle(page);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
};
const recoveryStorage = (page) => page.evaluate(async () => {
  const count = (name) => new Promise((resolve) => {
    const request = indexedDB.open(name);
    request.onupgradeneeded = () => { request.transaction.abort(); resolve(0); };
    request.onsuccess = () => {
      const db = request.result;
      if (!db.objectStoreNames.length) { db.close(); resolve(0); return; }
      const counter = db.transaction([...db.objectStoreNames]).objectStore(db.objectStoreNames[0]).count();
      counter.onsuccess = () => { db.close(); resolve(counter.result); };
      counter.onerror = () => { db.close(); resolve(-1); };
    };
    request.onerror = () => resolve(0);
  });
  const databases = indexedDB.databases ? (await indexedDB.databases()).map((db) => db.name).filter((name) => name.startsWith("swooshz_")) : [];
  const files = {};
  for (const name of databases) files[name] = await count(name);
  return {
    keys: Object.keys(localStorage).filter((key) => key.startsWith("swooshz_")).sort(),
    files,
  };
});

try {
  await run.start(scenario);
  const tabA = await run.signedInPage();
  const browserContext = tabA.context();
  await run.buildToBasis(tabA, { knownDetails: "Tab A quote" });
  await idle(tabA);
  const quoteX = (await view(tabA)).quote;
  let tabB = null;
  let quoteY = "";

  await scenarioStep("newTabOpensDashboard", async () => {
    tabB = await openTab(browserContext);
    const opened = await view(tabB);
    result.newTab = opened;
    check("newTabOpensDashboard", opened.view === "dashboard" && opened.quote !== quoteX, opened);
  });

  await scenarioStep("refreshKeepsEachTabsOwnQuote", async () => {
    await toDashboard(tabB);
    await run.buildToBasis(tabB, { knownDetails: "Tab B quote" });
    await idle(tabB);
    quoteY = (await view(tabB)).quote;
    await reload(tabA);
    const a = await view(tabA);
    await reload(tabB);
    const b = await view(tabB);
    result.refresh = { quoteX, quoteY, a: a.quote, b: b.quote };
    check("refreshKeepsEachTabsOwnQuote", quoteY && quoteY !== quoteX && a.view === "quote" && a.quote === quoteX
      && b.view === "quote" && b.quote === quoteY, result.refresh);
    check("refreshRestoresOwnFiles", a.files > 0 && a.filePayloads === a.files && b.files > 0 && b.filePayloads === b.files, { a, b });
  });

  await scenarioStep("otherTabsNewQuoteKeepsFiles", async () => {
    await toDashboard(tabB);
    await tabB.locator("#newQuoteButton").click();
    await tabB.locator("#imageIntake").waitFor({ state: "visible" });
    await idle(tabB);
    await reload(tabA);
    const a = await view(tabA);
    result.afterOtherNewQuote = a;
    check("otherTabsNewQuoteKeepsFiles", a.quote === quoteX && a.files > 0 && a.filePayloads === a.files, a);
  });

  await scenarioStep("duplicateTabOpensDashboard", async () => {
    const copied = await tabA.evaluate(() => Object.entries(window.sessionStorage));
    const duplicate = await openTab(browserContext, { sessionStorageCopy: copied });
    const opened = await view(duplicate);
    const ids = await duplicate.evaluate(() => Object.entries(window.sessionStorage));
    await duplicate.close();
    await reload(tabA);
    const a = await view(tabA);
    result.duplicate = { opened, a: a.quote };
    check("duplicateTabOpensDashboard", opened.view === "dashboard" && opened.quote !== quoteX
      && JSON.stringify(ids) !== JSON.stringify(copied), { opened, copiedKeys: copied.map(([key]) => key) });
    check("duplicateLeavesOriginalTab", a.view === "quote" && a.quote === quoteX, a);
  });

  // The same with the browser's own Duplicate, which no page can start: a small extension made for this check asks the
  // browser for it, as the tab's menu does. It needs a browser profile of its own.
  await scenarioStep("browsersOwnDuplicateOpensDashboard", async () => {
    const extension = path.join(run.runRoot, "duplicate-extension");
    await fs.mkdir(extension);
    await fs.writeFile(path.join(extension, "manifest.json"), JSON.stringify({ manifest_version: 3, name: "Synthetic Duplicate", version: "1", background: { service_worker: "background.js" } }));
    await fs.writeFile(path.join(extension, "background.js"), "");
    const own = await chromium.launchPersistentContext(path.join(run.runRoot, "duplicate-profile"), { channel: "chromium", headless: true,
      viewport: { width: 1280, height: 900 }, args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`] });
    try {
      await own.route("**/*", (route) => (run.server.boundary.admit(route.request().url()) ? route.fallback() : route.abort("blockedbyclient")));
      const worker = own.serviceWorkers()[0] || await own.waitForEvent("serviceworker", { timeout: 30000 });
      const original = own.pages()[0];
      original.on("pageerror", (error) => run.pageErrors.push(error.message));
      await original.setExtraHTTPHeaders({ "X-Forwarded-For": "198.51.100.43" });
      await signIn(original, run.server.baseUrl);
      await run.buildToBasis(original, { knownDetails: "Synthetic duplicated quote" });
      await idle(original);
      const shown = async (page) => ({ ...await view(page), step: await page.evaluate(() => state.activeSidePanel), typed: await page.evaluate(() => elements.knownDetails.value),
        lines: await page.locator("#basisReviewSurface li[data-basis-key]").allInnerTexts(), dialog: await dialogTitle(page) });
      const before = await shown(original);
      const duplicate = async () => {
        await original.bringToFront();
        const [copy] = await Promise.all([own.waitForEvent("page", { timeout: 30000 }), worker.evaluate(async () => {
          const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
          await chrome.tabs.duplicate(tab.id);
        })]);
        return copy;
      };
      const copy = await duplicate();
      await booted(copy);
      const opened = await shown(copy);
      const left = await shown(original);
      await reload(original);
      const refreshed = await shown(original);
      await reload(copy);
      const copyRefreshed = await shown(copy);
      const onDashboard = (tab) => tab.view === "dashboard" && !tab.quote && !tab.dialog;
      const same = (tab) => JSON.stringify(tab) === JSON.stringify(before);
      result.browsersDuplicate = { before, opened, left, refreshed, copyRefreshed };
      check("browsersOwnDuplicateOpensDashboard", before.view === "quote" && before.quote && onDashboard(opened) && onDashboard(copyRefreshed), result.browsersDuplicate);
      check("browsersOwnDuplicateLeavesOriginalTab", before.step === "basis" && before.typed === "Synthetic duplicated quote" && before.lines.length > 0
        && before.files > 0 && same(left) && same(refreshed), result.browsersDuplicate);
      await copy.close();

      // The sign-in ends, and the tab is duplicated while it shows a sign-in page, or while it still shows the quote. Only the
      // copy gives up the tab's id; the tab has its quote, its words and its file again after the sign-in (#209).
      const tabId = (page) => page.evaluate(() => window.sessionStorage.getItem("swooshz_tab_id_v1"));
      const ownId = await tabId(original);
      let address = 50;
      const signInAgain = async (page) => {
        await page.setExtraHTTPHeaders({ "X-Forwarded-For": `198.51.100.${address += 1}` });
        await signIn(page, run.server.baseUrl);
        await booted(page);
        return { id: await tabId(page), ...await shown(page) };
      };
      const toSignInPage = async () => {
        await original.reload();
        await original.locator("body.auth-page").waitFor();
      };
      // The app opens on the Dashboard after a sign-in, with the tab's quote behind it.
      const keepsItsQuote = (tab) => tab.id === ownId && !tab.dialog && ["quote", "version", "typed", "files", "filePayloads"].every((key) => tab[key] === before[key]);
      result.signInPages = {};
      for (const [name, from] of [["aDuplicateOfTheSignInPageTakesItsOwnId", "signIn"], ["aDuplicateOfASignedOutQuoteTakesItsOwnId", "quote"]]) {
        await own.clearCookies();
        if (from === "signIn") await toSignInPage();
        const signInCopy = await duplicate();
        await signInCopy.locator("body.auth-page").waitFor();
        await signInCopy.waitForFunction(() => !window.sessionStorage.getItem("swooshz_tab_id_v1"), null, { timeout: 10000 }).catch(() => {});
        if (from === "quote") await toSignInPage();
        // Longer than a sign-in page waits before it asks whether it is the copy.
        await original.waitForTimeout(1500);
        const tab = await signInAgain(original);
        const copied = await signInAgain(signInCopy);
        result.signInPages[name] = { ownId, tab, copied };
        check(name, keepsItsQuote(tab) && copied.id && copied.id !== ownId && onDashboard(copied), result.signInPages[name]);
        await signInCopy.close();
      }

      // No copy, but a slow computer: the page is busy right after it asks for its lock, or gets the lock late.
      await original.addInitScript(() => {
        if (!("locks" in navigator)) return;
        const request = navigator.locks.request.bind(navigator.locks);
        navigator.locks.request = (name, ...rest) => {
          const slow = window.localStorage.getItem("synthetic_slow_sign_in");
          if (!slow || !name.startsWith("swooshz_tab_sign_in")) return request(name, ...rest);
          if (slow === "late") return new Promise((resolve) => { setTimeout(resolve, 1500); }).then(() => request(name, ...rest));
          const answer = request(name, ...rest);
          for (const until = performance.now() + 1500; performance.now() < until;);
          return answer;
        };
      });
      for (const slow of ["busy", "late"]) {
        await own.clearCookies();
        await original.evaluate((how) => window.localStorage.setItem("synthetic_slow_sign_in", how), slow);
        await toSignInPage();
        await original.waitForTimeout(3500);
        await toSignInPage();
        await original.waitForTimeout(3500);
        result.signInPages[slow] = { ownId, tab: await signInAgain(original) };
        check(`aSlowSignInPageKeepsItsQuote_${slow}`, keepsItsQuote(result.signInPages[slow].tab), result.signInPages[slow]);
      }
    } finally {
      await own.close();
    }
  });

  // The other computer changes a line and saves it: the step tab saves the tick at once.
const saveLineChange = async (page, lineId, tag) => {
  const before = await page.evaluate(() => state.pricingDraftVersion);
  if (await page.evaluate(() => state.activeSidePanel) !== "basis") await run.openPanel(page, "basis");
  await run.tag(page, lineId, tag);
  await run.openPanel(page, "images");
  await idle(page);
  const after = await page.evaluate(() => state.pricingDraftVersion);
  if (!after || after === before) throw new Error(`the other computer's ${lineId} change was not saved`);
  return after;
};

// Another computer opens quote X and saves a change; tab A, unchanged since its own last save, then refreshes.
  const device2 = await run.signedInPage();
  await scenarioStep("newerServerCopyWinsOnRefresh", async () => {
    // Tab A opens quote X from its Dashboard first, so this check stands on its own whatever the checks above found.
    await toDashboard(tabA);
    await tabA.evaluate(() => loadQuoteDashboard());
    await tabA.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    await run.openDashboardQuote(tabA, quoteX);
    await idle(tabA);
    await device2.evaluate(() => loadQuoteDashboard());
    await device2.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    await run.openDashboardQuote(device2, quoteX);
    const serverVersion = await saveLineChange(device2, "spotlight", "Exclude");
    await reload(tabA);
    const a = await view(tabA);
    result.serverWins = { serverVersion, a, dialog: await dialogTitle(tabA) };
    check("newerServerCopyWinsOnRefresh", a.view === "quote" && a.quote === quoteX && a.version === serverVersion
      && a.tags.spotlight === "Exclude" && result.serverWins.dialog === "", result.serverWins);
  });

  // Tab A changes a line that has not reached the server (any save it sends is held back); the other computer saves
  // again. On refresh tab A keeps its change, holds it ("Quote not saved") and the server copy stays as the other
  // computer saved it.
  await scenarioStep("unsavedChangeHeldOnRefresh", async () => {
    let release;
    const gate = new Promise((resolve) => { release = resolve; });
    const held = [];
    const handler = async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      held.push(route);
      await gate;
      await route.abort().catch(() => {});
    };
    await tabA.route("**/api/quote-sessions**", handler);
    await run.tag(tabA, "carpet", "Exclude");
    await tabA.waitForFunction(() => !quoteSessionDraftSaveTimer, null, { timeout: 30000 });
    await saveLineChange(device2, "spotlight", "Include");
    const serverBefore = JSON.stringify((await run.record(quoteX)).draft_state);
    const navigation = tabA.reload();
    release();
    await navigation;
    await tabA.unroute("**/api/quote-sessions**", handler);
    await booted(tabA);
    await tabA.waitForFunction(() => document.querySelector("#excelGeneratingModal")?.classList.contains("is-open"), null, { timeout: 15000 }).catch(() => {});
    const a = await view(tabA);
    const dialog = await dialogTitle(tabA);
    const serverAfter = JSON.stringify((await run.record(quoteX)).draft_state);
    result.heldOnRefresh = { a, dialog, heldSaves: held.length };
    check("unsavedChangeHeldOnRefresh", a.view === "quote" && a.quote === quoteX && a.version === false && a.tags.carpet === "Exclude"
      && dialog === "Quote not saved" && serverAfter === serverBefore, result.heldOnRefresh);
  });

  // A browser copy saved by the earlier build (one shared record) is adopted once by the first tab that opens; a held
  // copy that would land on the Dashboard opens with the "Quote not saved" dialog instead of being replaced quietly.
  await scenarioStep("earlierBuildCopyAdoptedOnce", async () => {
    const legacy = await device2.evaluate(() => {
      const key = Object.keys(localStorage).find((name) => name.startsWith("swooshz_quote_session_v2:"));
      const copy = JSON.parse(localStorage.getItem(key || "swooshz_quote_session_v1") || "null");
      return copy ? JSON.stringify({ ...copy, pricingDraftVersion: false, activeAppView: "dashboard" }) : "";
    });
    const legacyContext = await run.signedInPage();
    await legacyContext.evaluate((text) => {
      for (const key of Object.keys(localStorage)) if (key.startsWith("swooshz_quote_session") || key.startsWith("swooshz_workspace_view")) localStorage.removeItem(key);
      localStorage.setItem("swooshz_quote_session_v1", text);
    }, legacy);
    await reload(legacyContext);
    await legacyContext.waitForFunction(() => document.querySelector("#excelGeneratingModal")?.classList.contains("is-open"), null, { timeout: 15000 }).catch(() => {});
    const adopted = await view(legacyContext);
    const dialog = await dialogTitle(legacyContext);
    const keys = await legacyContext.evaluate(() => Object.keys(localStorage).filter((key) => key.startsWith("swooshz_quote_session")));
    const second = await openTab(legacyContext.context());
    const secondView = await view(second);
    result.legacy = { adopted, dialog, keys, secondView };
    check("earlierBuildCopyAdoptedOnce", Boolean(legacy) && adopted.quote === quoteX && !keys.includes("swooshz_quote_session_v1")
      && secondView.view === "dashboard" && secondView.quote !== quoteX, result.legacy);
    check("heldEarlierCopyOpensWithDialog", adopted.view === "quote" && adopted.version === false && dialog === "Quote not saved", result.legacy);
    await legacyContext.context().close();
  });

  // A tab builds its own quote and saves a change (moving to the next step saves the whole quote), then the other
  // computer saves another. The tab holds nothing the server lacks, so on refresh the newer server copy replaces it
  // with no dialog. A quote built in the tab, not loaded from the server, is what this needs.
  await scenarioStep("serverCopyWinsAfterOwnSave", async () => {
    const tabC = await openTab(browserContext);
    await run.buildToBasis(tabC, { knownDetails: "Tab C quote" });
    await idle(tabC);
    const quoteZ = (await view(tabC)).quote;
    const ownVersion = await saveLineChange(tabC, "carpet", "Exclude");
    await toDashboard(device2);
    await device2.evaluate(() => loadQuoteDashboard());
    await device2.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    await run.openDashboardQuote(device2, quoteZ);
    const serverVersion = await saveLineChange(device2, "spotlight", "Exclude");
    await reload(tabC);
    const c = await view(tabC);
    result.serverWinsAfterOwnSave = { ownVersion, serverVersion, c, dialog: await dialogTitle(tabC) };
    await tabC.close();
    check("serverCopyWinsAfterOwnSave", c.view === "quote" && c.quote === quoteZ && c.version === serverVersion
      && c.tags.carpet === "Exclude" && c.tags.spotlight === "Exclude" && result.serverWinsAfterOwnSave.dialog === "",
      result.serverWinsAfterOwnSave);
  });

  // Logout from any tab clears every tab's copy, files and an unfinished Dashboard action. An open tab with refused work then
  // goes to the Signed out page by itself and stores that work again, for the same person only.
  await scenarioStep("logoutLeavesNothing", async () => {
    if (!tabB) throw new Error("tab B never opened");
    await toDashboard(tabB);
    await tabB.evaluate((id) => saveDashboardOperation({ type: "modify", sourceSessionId: id }), quoteY || quoteX);
    const before = await recoveryStorage(tabB);
    const heldTab = await tabA.evaluate(() => browserTabRecovery.id);
    const logout = new LogoutPage(tabB);
    const asked = await logout.press();
    const stayed = asked.signedOut ? null : await (async () => {
      await logout.cancel();
      const records = await recoveryStorage(tabB);
      await reload(tabA);
      return { records, tabA: await view(tabA), dialog: await dialogTitle(tabA) };
    })();
    check("logoutAsksForAnotherTabsRefusedQuote", logout.asks(asked, "Work in another tab is not saved and may be lost.", "Finish or save it in that tab first. If that tab is closed, press Modify quote on its quote in the Dashboard.")
      && stayed.records.keys.length === before.keys.length && stayed.tabA.version === false && stayed.dialog === "Quote not saved", { asked, stayed });
    if (!asked.signedOut) {
      await logout.press();
      await logout.anyway();
    }
    await tabA.waitForURL((url) => url.pathname === "/signed-out", { timeout: 30000 });
    const after = await recoveryStorage(tabB);
    result.logout = { before, after, heldTab };
    check("logoutLeavesNothing", before.keys.length > 0 && after.keys.includes(`swooshz_quote_session_v2:${heldTab}`)
      && after.keys.every((key) => key.endsWith(`:${heldTab}`)), result.logout);
  });

  // The earlier build's file store at boot: files no quote copy names are removed, a named one stays for the tab that
  // adopts its copy, and a file saved under another sign-in empties that store and leaves this person's copies. Each boot
  // after that answers the sign-in check from its list of the stored files' sign-ins and reads no stored file.
  await scenarioStep("earlierBuildFilesAtBoot", async () => {
    const page = await run.signedInPage();
    try {
      const otherTab = "f".repeat(32);
      const seedEarlierFiles = (records) => page.evaluate(({ records, otherTab }) => new Promise((resolve, reject) => {
        const scope = currentBrowserRecoveryScope();
        // Another tab's copy, seen just now, that names one of the earlier build's files.
        localStorage.setItem(`swooshz_quote_session_v2:${otherTab}`, JSON.stringify({ version: 1, browserRecoveryScope: scope,
          quoteSessionId: "", images: [{ name: "synthetic.png", session_file_key: "named-file" }] }));
        localStorage.setItem(`swooshz_tab_seen_v1:${otherTab}`, String(Date.now()));
        const request = indexedDB.open("swooshz_quote_session_files_v1", 1);
        request.onupgradeneeded = () => request.result.createObjectStore("reference_files", { keyPath: "session_file_key" });
        request.onerror = () => reject(request.error);
        request.onsuccess = () => {
          const db = request.result;
          const transaction = db.transaction("reference_files", "readwrite");
          for (const [key, recordScope] of records) transaction.objectStore("reference_files").put({ session_file_key: key,
            browserRecoveryScope: recordScope === "own" ? scope : recordScope, data_url: "data:text/plain;base64,AA==" });
          transaction.oncomplete = () => { db.close(); resolve(scope); };
          transaction.onerror = () => reject(transaction.error);
        };
      }), { records, otherTab });
      const earlierFileKeys = () => page.evaluate(() => new Promise((resolve) => {
        const request = indexedDB.open("swooshz_quote_session_files_v1");
        request.onupgradeneeded = () => { request.transaction.abort(); resolve(null); };
        request.onerror = () => resolve(null);
        request.onsuccess = () => {
          const db = request.result;
          if (!db.objectStoreNames.contains("reference_files")) { db.close(); resolve([]); return; }
          const keys = db.transaction("reference_files").objectStore("reference_files").getAllKeys();
          keys.onsuccess = () => { db.close(); resolve(keys.result.sort()); };
          keys.onerror = () => { db.close(); resolve(null); };
        };
      }));
      await seedEarlierFiles([["named-file", "own"], ["unnamed-file", "own"]]);
      await reload(page);
      const trimmed = { earlier: await earlierFileKeys(), storage: await recoveryStorage(page) };
      await seedEarlierFiles([["other-sign-in-file", "synthetic-other-sign-in"]]);
      await reload(page);
      const purged = { earlier: await earlierFileKeys(), storage: await recoveryStorage(page) };
      // A boot with no list reads the stored files once and writes it; the boots after it read none.
      await reload(page);
      await page.addInitScript(() => {
        window.__storedFileReads = 0;
        const openCursor = IDBObjectStore.prototype.openCursor;
        IDBObjectStore.prototype.openCursor = function (...args) {
          if (this.transaction.db.name === "swooshz_quote_session_files_v2") window.__storedFileReads += 1;
          return openCursor.apply(this, args);
        };
      });
      await reload(page);
      const listedBoot = { reads: await page.evaluate(() => window.__storedFileReads),
        list: await page.evaluate(() => localStorage.getItem("swooshz_session_file_scopes_v1")) };
      result.earlierBuildFiles = { trimmed, purged, listedBoot };
      check("earlierBuildFilesWithoutCopyRemoved", JSON.stringify(trimmed.earlier) === JSON.stringify(["named-file"])
        && trimmed.storage.keys.includes(`swooshz_quote_session_v2:${otherTab}`), result.earlierBuildFiles);
      // The store itself stays, empty: deleting it would wait for a tab still open on the earlier build.
      check("earlierBuildOtherSignInFilesPurge", JSON.stringify(purged.earlier) === "[]"
        && purged.storage.keys.includes(`swooshz_quote_session_v2:${otherTab}`)
        && Object.values(purged.storage.files).every((count) => count === 0), result.earlierBuildFiles);
      check("bootReadsNoStoredFile", listedBoot.reads === 0 && Array.isArray(JSON.parse(listedBoot.list || "null")),
        result.earlierBuildFiles);
    } finally {
      await page.context().close();
    }
  });

  await device2.context().close();
  await browserContext.close();

  // The saves that re-render Output: Next on Quote Basis (Confirm), an Output edit, and restoring a row's reference
  // price. After each, the other computer saves the quote and the tab refreshes: the newer server copy loads with no
  // dialog. Output rebuilds its rendered rows after the save, so this fails when that rendering counts as a change.
  // It runs last on a restarted server (same data), so the checks above leave it room under the per-minute save limit.
  const otherComputerRenames = async (device2, quote, title) => {
    await toDashboard(device2);
    await device2.evaluate(() => loadQuoteDashboard());
    await device2.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    await run.openDashboardQuote(device2, quote);
    await idle(device2);
    const before = await device2.evaluate(() => state.pricingDraftVersion);
    await run.openPanel(device2, "customer");
    await device2.locator("#projectTitleEditor").fill(title);
    await device2.locator("#sideNextButton").click();
    await device2.waitForFunction(() => state.activeSidePanel === "quote_company" && !appIsBusy(), null, { timeout: 30000 });
    await idle(device2);
    const after = await device2.evaluate(() => state.pricingDraftVersion);
    if (!after || after === before) throw new Error("the other computer's change was not saved");
    return after;
  };
  const outputState = (page) => page.evaluate(() => ({
    view: state.activeAppView, quote: state.quoteSessionId || "", version: state.pricingDraftVersion,
    clean: recoveryCleanDraftVersion(), title: String(document.querySelector("#projectTitle")?.value || "").trim(),
  }));
  let renames = 0;
  const serverWinsAfter = async (name, page, device2, quote, action) => {
    let stage = "the tab's change";
    const staged = async (next, body) => { stage = next; return body(); };
    let saved, serverVersion;
    renames += 1;
    const title = `Synthetic Project ${renames}`;
    try {
      await action();
      await staged("the tab's save", () => idle(page));
      saved = await outputState(page);
      serverVersion = await staged("the other computer's save", () => otherComputerRenames(device2, quote, title));
      await staged("the refresh", () => reload(page));
    } catch (error) {
      throw new Error(`${name}, ${stage}: ${String(error?.message || error).slice(0, 300)}`);
    }
    const after = await outputState(page);
    const detail = { saved, serverVersion, after, dialog: await dialogTitle(page) };
    result[name] = detail;
    check(name, saved.clean === saved.version && after.view === "quote" && after.quote === quote
      && after.version === serverVersion && after.title === title && detail.dialog === "", detail);
  };
  await scenarioStep("serverCopyWinsAfterOutputSaves", async () => {
    await run.restartServer();
    const tabD = await run.signedInPage();
    const otherComputer = await run.signedInPage();
    try {
      await run.buildToBasis(tabD, { knownDetails: "Tab D quote" });
      await idle(tabD);
      const quoteW = (await view(tabD)).quote;
      await serverWinsAfter("serverCopyWinsAfterNextOnQuoteBasis", tabD, otherComputer, quoteW, async () => {
        await run.tag(tabD, "carpet", "Exclude");
        await run.tickOpenLines(tabD);
        await run.confirm(tabD);
        await tabD.waitForFunction(() => state.activeSidePanel === "output" && !state.isPreparingOutput && !appIsBusy(),
          null, { timeout: 60000 });
      });
      const editor = (field) => tabD.locator(`[data-output-editor-field="${field}"]`);
      const cell = (field) => tabD.locator(`[data-output-edit-field="${field}"][data-output-row="0"]`);
      await serverWinsAfter("serverCopyWinsAfterOutputEdit", tabD, otherComputer, quoteW, async () => {
        if (await tabD.evaluate(() => state.activeSidePanel) !== "output") await run.openPanel(tabD, "output");
        await cell("unit_price_override").locator(".output-cell-text").click();
        await editor("unit_price_override").fill("99");
        await editor("unit_price_override").press("Enter");
      });
      await serverWinsAfter("serverCopyWinsAfterReferencePrice", tabD, otherComputer, quoteW, async () => {
        if (await tabD.evaluate(() => state.activeSidePanel) !== "output") await run.openPanel(tabD, "output");
        await cell("unit_price_override").click();
        await tabD.locator("[data-output-reference-action]").click();
        await tabD.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
      });
    } finally {
      await tabD.context().close();
      await otherComputer.context().close();
    }
  });

  // Text typed in a formatted box (Customer's client name; Quote Company's payment terms, then made italic) and the quote
  // date made bold are saved to the server soon after with nothing else pressed, as a plain box's text is. The tab is closed
  // and the quote opened anew.
  await scenarioStep("formattedBoxTextIsSaved", async () => {
    const tab = await run.signedInPage();
    const out = result.formattedBox = {};
    try {
      await run.buildToBasis(tab, { knownDetails: "Formatted box quote" });
      await run.tickOpenLines(tab);
      await run.confirm(tab);
      await idle(tab);
      const quote = (await view(tab)).quote;
      const savedWith = (test) => tab.waitForRequest((request) => request.method() === "POST" && new URL(request.url()).pathname === "/api/quote-sessions"
        && test(request.postDataJSON()?.draft_state?.quoteDetails || {}), { timeout: 10000 }).then(() => true, () => false);
      const typeInto = async (selector, text) => {
        await tab.locator(selector).click();
        await tab.keyboard.press("Control+A");
        await tab.keyboard.type(text);
      };
      await run.openPanel(tab, "quote_company");
      let saved = savedWith((details) => (details.quote_text?.payment_terms || []).join("|") === "Synthetic typed terms");
      await typeInto("#paymentTermsEditor", "Synthetic typed terms");
      out.paymentTerms = await saved;
      saved = savedWith((details) => /<(i|em)>Synthetic typed terms<\/(i|em)>/.test(details.rich_text?.paymentTerms || ""));
      await tab.locator("#paymentTermsEditor").click();
      await tab.keyboard.press("Control+A");
      await tab.keyboard.press("Control+I");
      out.italic = await saved;
      await run.openPanel(tab, "customer");
      saved = savedWith((details) => details.client?.name === "Synthetic Typed Customer");
      await typeInto("#clientNameEditor", "Synthetic Typed Customer");
      out.clientName = await saved;
      saved = savedWith((details) => /<(b|strong)>/.test(details.rich_text?.quoteDate || ""));
      await tab.locator("#quoteDate").focus();
      await tab.locator('[data-date-format-command="bold"]').click();
      out.boldDate = await saved;
      await idle(tab);
      await tab.context().close();
      const reopened = await run.signedInPage();
      try {
        await run.openDashboardQuote(reopened, quote);
        out.reopened = await reopened.evaluate(() => ({ client: elements.clientName.value, terms: elements.paymentTerms.value,
          italic: /<(i|em)>/.test(document.querySelector("#paymentTermsEditor").innerHTML), boldDate: state.quoteDateFormat.bold }));
      } finally {
        await reopened.context().close();
      }
    } finally {
      await tab.context().close().catch(() => {});
    }
    check("formattedBoxTextIsSaved", out.clientName && out.paymentTerms && out.italic && out.boldDate && out.reopened?.client === "Synthetic Typed Customer"
      && out.reopened.terms === "Synthetic typed terms" && out.reopened.italic && out.reopened.boldDate, out);
  });

  result.failed = failed;
  if (failed.length) throw new Error("tab recovery checks failed: " + JSON.stringify(failed));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
