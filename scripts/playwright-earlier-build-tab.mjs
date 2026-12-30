// A tab still open on the earlier build while other tabs load this one, as on the day of a release (#209). The earlier
// build keeps its file store open, so a delete of that store stays pending until the tab closes, and every later open
// waits behind the delete. Here a page holds that store the same way. On each path that clears the store (the boot
// clean-up, a tab adopting the earlier build's copy, another sign-in's files, Logout) a new tab and a refresh must still
// open, and what the earlier build saves afterwards must not be lost. When the store answers late, boot goes on without it: another
// sign-in's file found late still removes what other tabs left, and this tab keeps its quote.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
// A quote whose files the page has not loaded keeps them all the same: a save never empties the server's files, the header
// logo included, and the files come back from the earlier store, or from the server while that store does not answer.
import { signIn } from "./internal-password-browser-test.mjs";
import fs from "node:fs/promises";
import path from "node:path";
import { picturesHere } from "./lib/basis-click-probe.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("earlier-build-tab");
const BOOT_LIMIT_MS = 20000;
const otherTab = "f".repeat(32);
const line = { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm",
  keyword: "synthetic-floors-synthetic-carpet-tile" };
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "synthetic-floors", title: line.section, lines: [
    { id: line.id, tag: "Include", text: line.text, quantity: line.quantity, unit: line.unit, confidence_pct: 95, pricing_keyword: line.keyword }] }],
  line_items: [{ source_basis_line_id: line.id, section: line.section, description: line.text, quantity: line.quantity, unit: line.unit,
    pricing_keyword: line.keyword }],
} };

const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};
const scenarioStep = async (name, body) => {
  try { await body(); } catch (error) { check(name, false, String(error?.message || error).slice(0, 600)); }
};

// How long the page took to open, or null when it was still booting at the limit.
const bootTime = async (page) => {
  const started = Date.now();
  return page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && !state.quoteSessionRestoreBusy,
    null, { timeout: BOOT_LIMIT_MS }).then(() => Date.now() - started, () => null);
};
const refresh = async (page) => { await page.reload(); return bootTime(page); };
const openTab = async (context, { prepare = async () => {} } = {}) => {
  const page = await context.newPage();
  await prepare(page);
  page.on("pageerror", (error) => run.pageErrors.push(error.message));
  await page.goto(run.server.baseUrl + "/");
  return { page, boot: await bootTime(page) };
};
const view = (page) => page.evaluate(() => ({ view: state.activeAppView, quote: state.quoteSessionId || "", files: state.images.length,
  filePayloads: state.images.filter((image) => referenceFileHasPayload(image)).length, logo: Boolean(state.headerLogo?.data_url),
  basisLocked: document.querySelector('button[data-side-panel="basis"]').disabled }));
const opensQuoteWithFiles = (opened, quote) => opened.view === "quote" && opened.quote === quote && opened.files > 0
  && opened.filePayloads === opened.files && opened.logo && !opened.basisLocked;
const settled = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
// A step tab, with the save it makes finished.
const stepTab = async (page, panel) => { await run.openPanel(page, panel); await settled(page); };

// The tab on the earlier build: a page of this site that opens the earlier build's file store as that build does (no
// versionchange handler) and keeps it open.
const openEarlierBuildTab = async (context) => {
  await context.route("**/synthetic-earlier-build-tab", (route) => route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>Earlier build</title>" }));
  const page = await context.newPage();
  await page.goto(run.server.baseUrl + "/synthetic-earlier-build-tab");
  await page.evaluate(() => new Promise((resolve, reject) => {
    const request = indexedDB.open("swooshz_quote_session_files_v1", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("reference_files", { keyPath: "session_file_key" });
    request.onerror = () => reject(request.error);
    request.onsuccess = () => { window.earlierFiles = request.result; resolve(); };
  }));
  return page;
};
// The earlier build saves: its shared copy first (when given), then its files.
const earlierBuildSaves = (page, files, copy = null) => page.evaluate(({ files, copy }) => new Promise((resolve, reject) => {
  if (copy) localStorage.setItem("swooshz_quote_session_v1", JSON.stringify(copy));
  const transaction = window.earlierFiles.transaction("reference_files", "readwrite");
  files.forEach((file) => transaction.objectStore("reference_files").put(file));
  transaction.oncomplete = () => resolve();
  transaction.onerror = () => reject(transaction.error);
}), { files, copy });
const earlierFileKeys = (page) => page.evaluate(() => new Promise((resolve) => {
  const keys = window.earlierFiles.transaction("reference_files").objectStore("reference_files").getAllKeys();
  keys.onsuccess = () => resolve(keys.result.sort());
}));
// Keeps a write to the earlier store running until released, so every other use of the store waits.
const holdEarlierStore = (page) => page.evaluate(() => {
  window.releaseEarlierStore = false;
  const store = window.earlierFiles.transaction("reference_files", "readwrite").objectStore("reference_files");
  const keepRunning = () => { if (!window.releaseEarlierStore) store.get("none").onsuccess = keepRunning; };
  keepRunning();
});
const releaseEarlierStore = (page) => page.evaluate(() => { window.releaseEarlierStore = true; });
const scopeOf = (page) => page.evaluate(() => currentBrowserRecoveryScope());

try {
  await run.start(scenario);
  // One quote saved in this build's way gives the copy and files the earlier build would hold for it.
  const builder = await run.signedInPage();
  await run.buildToBasis(builder, { knownDetails: "Synthetic quote" });
  await run.tickOpenLines(builder);
  await run.confirm(builder); // a finished quote: every step opens, and it has a logo
  await settled(builder);
  const saved = await builder.evaluate(async () => {
    saveSessionState();
    await persistSessionFiles(sessionFileRecordsFromDraft());
    return { copy: JSON.parse(localStorage.getItem(tabRecordKey("swooshz_quote_session_v2"))), files: sessionFileRecordsFromDraft() };
  });
  const quote = saved.copy.quoteSessionId;
  await builder.context().close();
  // The quote as the server holds it, put back before each case that saves it, so no case depends on another's saves.
  const quoteDirectory = path.dirname(run.recordPath(quote));
  const savedQuoteDirectory = path.join(run.runRoot, "saved-quote");
  await fs.cp(quoteDirectory, savedQuoteDirectory, { recursive: true });
  const resetServerQuote = async () => {
    await fs.rm(quoteDirectory, { recursive: true, force: true });
    await fs.cp(savedQuoteDirectory, quoteDirectory, { recursive: true });
  };
  const serverQuote = async (page, id = quote) => (await (await page.request.get(run.server.baseUrl + "/api/quote-sessions/" + id)).json()).quote_session;
  const serverFiles = async (page, id = quote) => ((await serverQuote(page, id)).draft_files || [])
    .map((file) => `${file.file_role}:${file.name}:${String(file.data_url || "").length}`).sort();
  const allFiles = (files) => files.length === saved.files.length && files.some((file) => file.startsWith("quote_company_logo:"));
  // This tab cannot read the quote from the server (a dropped connection); its saves still go through.
  const withoutServerCopy = (page) => page.route("**/api/quote-sessions/" + quote, (route) => (route.request().method() === "GET" ? route.abort() : route.fallback()));
  const earlierCopy = (scope, fields = {}) => {
    const { cleanAt, ...copy } = saved.copy;
    return { ...copy, browserRecoveryScope: scope, ...fields };
  };
  const earlierFiles = (scope) => saved.files.map((file) => ({ ...file, browserRecoveryScope: scope }));
  const plainFile = (key, scope) => ({ session_file_key: key, browserRecoveryScope: scope, data_url: "data:text/plain;base64,AA==" });
  const inBrowser = async (body) => {
    const page = await run.signedInPage();
    await bootTime(page);
    try { await body(page, page.context(), await scopeOf(page)); } finally { await page.context().close(); }
  };

  // Boot clean-up: the first page load of this build removes a file no copy names. Every later load still opens, and
  // the quote the earlier build's tab saves after that is still there once that tab closes.
  await scenarioStep("opensAfterBootCleanUp", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, [plainFile("unnamed-file", scope)]);
    const boots = { first: await refresh(page) };
    boots.newTab = (await openTab(context)).boot;
    boots.refresh = await refresh(page);
    result.bootCleanUp = { boots, left: await earlierFileKeys(earlier) };
    check("opensAfterBootCleanUp", Object.values(boots).every((ms) => ms !== null) && result.bootCleanUp.left.length === 0, result.bootCleanUp);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    await earlier.close();
    const { page: adopting, boot } = await openTab(context);
    result.savedAfterCleanUp = { boot, ...(boot === null ? {} : await view(adopting)) };
    check("earlierTabsLaterWorkIsKept", opensQuoteWithFiles(result.savedAfterCleanUp, quote), result.savedAfterCleanUp);
  }));

  // A tab adopts the earlier build's copy and its files. Its refresh and a new tab still open.
  await scenarioStep("opensAfterAdoptingTheCopy", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    const { page: adopting, boot } = await openTab(context);
    const adopted = await view(adopting);
    const boots = { adopting: boot, refresh: await refresh(adopting) };
    const refreshed = boots.refresh === null ? null : await view(adopting);
    boots.newTab = (await openTab(context)).boot;
    result.adopted = { boots, adopted, refreshed, left: await earlierFileKeys(earlier) };
    check("opensAfterAdoptingTheCopy", Object.values(boots).every((ms) => ms !== null) && opensQuoteWithFiles(adopted, quote)
      && Boolean(refreshed) && opensQuoteWithFiles(refreshed, quote) && result.adopted.left.length === 0, result.adopted);
  }));

  // Another sign-in's file there: the store is emptied although that tab is open.
  await scenarioStep("opensAfterAnotherSignInsPurge", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlier.evaluate(({ otherTab, scope }) => localStorage.setItem(`swooshz_quote_session_v2:${otherTab}`,
      JSON.stringify({ version: 1, browserRecoveryScope: scope, quoteSessionId: "", images: [] })), { otherTab, scope });
    await earlierBuildSaves(earlier, [plainFile("other-sign-in-file", "synthetic-other-sign-in")]);
    const boots = { purge: await refresh(page) };
    const copyLeft = await earlier.evaluate((id) => localStorage.getItem(`swooshz_quote_session_v2:${id}`) !== null, otherTab);
    boots.newTab = (await openTab(context)).boot;
    boots.refresh = await refresh(page);
    result.otherSignIn = { boots, copyLeft, left: await earlierFileKeys(earlier) };
    check("opensAfterAnotherSignInsPurge", Object.values(boots).every((ms) => ms !== null) && !copyLeft
      && result.otherSignIn.left.length === 0, result.otherSignIn);
  }));

  // Logout and the next sign-in. The server's sign-out reply also clears the site's storage, which closes that tab's
  // connection, so this guards the whole path rather than the emptied store.
  await scenarioStep("opensAfterLogout", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, [plainFile("named-file", scope)]);
    await page.locator("#topbarLogoutLink").click();
    await page.waitForURL(/signed-out|login/, { timeout: 30000 });
    const left = await earlierFileKeys(earlier).catch((error) => (/connection is clos/.test(String(error?.message)) ? [] : Promise.reject(error)));
    await signIn(page, run.server.baseUrl);
    const boots = { signIn: await bootTime(page) };
    boots.newTab = (await openTab(context)).boot;
    boots.refresh = await refresh(page);
    result.logout = { boots, left };
    check("opensAfterLogout", Object.values(boots).every((ms) => ms !== null) && left.length === 0, result.logout);
  }));

  // A delete of the store already waiting for that tab (left by a build that deleted it): the open behind it never
  // answers, and pages open all the same.
  await scenarioStep("opensBehindAWaitingDelete", () => inBrowser(async (page, context) => {
    await openEarlierBuildTab(context);
    await page.evaluate(() => new Promise((resolve) => {
      const request = indexedDB.deleteDatabase("swooshz_quote_session_files_v1");
      request.onblocked = () => resolve();
    }));
    const boots = { refresh: await refresh(page) };
    boots.newTab = (await openTab(context)).boot;
    result.waitingDelete = { boots };
    check("opensBehindAWaitingDelete", Object.values(boots).every((ms) => ms !== null), result.waitingDelete);
  }));

  // Each case signs in: the restart keeps them within the server's sign-in limit for a minute.
  await run.restartServer();

  // The store does not answer in time and the server's copy cannot be read: the tab opens without the files' content.
  // Nothing is pressed. The files, the header logo included, are back after a refresh, and the next saves keep them all.
  await scenarioStep("lateFilesComeBack", () => inBrowser(async (page, context, scope) => {
    await resetServerQuote();
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    await holdEarlierStore(earlier);
    const { page: adopting, boot } = await openTab(context, { prepare: withoutServerCopy });
    const opened = boot === null ? null : await view(adopting);
    const refreshing = adopting.reload();
    await releaseEarlierStore(earlier);
    await refreshing;
    const again = await bootTime(adopting);
    const refreshed = again === null ? null : await view(adopting);
    result.lateFiles = { boot, opened, again, refreshed };
    check("opensWhileTheStoreIsBusy", boot !== null && opened?.view === "quote" && opened.quote === quote
      && opened.filePayloads === 0 && !opened.logo, result.lateFiles);
    check("lateFilesComeBack", boot !== null && Boolean(refreshed) && opensQuoteWithFiles(refreshed, quote), result.lateFiles);
    await stepTab(adopting, "customer");
    await stepTab(adopting, "images");
    result.lateFiles.server = await serverFiles(adopting);
    check("savesAfterLateFilesKeepThemAll", allFiles(result.lateFiles.server), result.lateFiles);
  }));

  // The same, with a step tab pressed before the files are there: that save leaves the server's files as they are.
  await scenarioStep("saveWithoutContentKeepsServerFiles", () => inBrowser(async (page, context, scope) => {
    await resetServerQuote();
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    await holdEarlierStore(earlier);
    const versionBefore = (await serverQuote(page)).draft_version;
    const { page: adopting } = await openTab(context, { prepare: withoutServerCopy });
    const out = result.saveWithoutContent = { opened: await view(adopting), versionBefore };
    // A copy the earlier build kept does not say whether it was saved, so it is saved as it is opened (#209). That save
    // goes without the files, and the page says so (#209 row 34); staff close the message and go on.
    const message = adopting.locator("#excelGeneratingMessage");
    await message.filter({ hasText: "Any files or logo you added, replaced or removed may not be saved yet" }).waitFor({ timeout: 15000 });
    await adopting.locator("#excelGeneratingCloseButton").click();
    await stepTab(adopting, "customer");
    out.versionAfter = (await serverQuote(adopting)).draft_version;
    out.afterStepTab = await serverFiles(adopting);
    check("saveWithoutContentKeepsServerFiles", out.opened.filePayloads === 0 && !out.opened.logo
      && out.versionAfter !== out.versionBefore && allFiles(out.afterStepTab), out);
    // The store answers: the open page takes the files, and from then on its saves send them all again.
    await releaseEarlierStore(earlier);
    out.loaded = await adopting.waitForFunction(() => state.images.every((image) => referenceFileHasPayload(image)) && state.headerLogo?.data_url, null, { timeout: 15000 })
      .then(() => true, () => false);
    out.open = await view(adopting);
    check("lateFilesLoadIntoTheOpenPage", out.loaded && opensQuoteWithFiles(out.open, quote), out);
    const listsSent = [];
    adopting.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith("/api/quote-sessions")) listsSent.push(request.postDataJSON().draft_files?.length ?? null);
    });
    await stepTab(adopting, "images");
    await refresh(adopting);
    out.refreshed = await view(adopting);
    await stepTab(adopting, "customer");
    out.listsSent = listsSent;
    out.atEnd = await serverFiles(adopting);
    check("savesSendEveryFileOnceLoaded", opensQuoteWithFiles(out.refreshed, quote) && listsSent.includes(saved.files.length) && allFiles(out.atEnd), out);
  }));

  // The store stays busy but the server answers: the tab opens with the files the server holds.
  await scenarioStep("serverFilesFillIn", () => inBrowser(async (page, context, scope) => {
    await resetServerQuote();
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    await holdEarlierStore(earlier);
    const { page: adopting } = await openTab(context);
    const out = result.serverFilesFillIn = { opened: await view(adopting) };
    await stepTab(adopting, "customer");
    out.server = await serverFiles(adopting);
    check("serverFilesFillIn", opensQuoteWithFiles(out.opened, quote) && allFiles(out.server), out);
  }));

  // A large store: one pass over it takes longer than a page waits (measured here, so the case cannot pass by being
  // small). The quote's own files are read first, so the tab opens with them without the server's copy.
  await scenarioStep("ownFilesComeFirstInALargeStore", () => inBrowser(async (page, context, scope) => {
    await resetServerQuote();
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    const out = result.largeStore = { records: 0, passMs: 0 };
    const slowdown = 4;
    const slow = async (target) => {
      const devtools = await context.newCDPSession(target);
      await devtools.send("Emulation.setCPUThrottlingRate", { rate: slowdown });
      return devtools;
    };
    // Files of other quotes, after this quote's in key order or before it, until one pass is long enough.
    while (out.passMs < 4000 && out.records < 400000) {
      await earlier.evaluate(({ from, scope }) => new Promise((resolve, reject) => {
        const transaction = window.earlierFiles.transaction("reference_files", "readwrite");
        const store = transaction.objectStore("reference_files");
        for (let index = from; index < from + 20000; index += 1) {
          store.put({ session_file_key: `${index % 2 ? "0" : "z"}-other-quote-${index}`, browserRecoveryScope: scope, data_url: "data:text/plain;base64,AA==" });
        }
        transaction.oncomplete = resolve;
        transaction.onerror = () => reject(transaction.error);
      }), { from: out.records, scope });
      out.records += 20000;
      const devtools = await slow(earlier);
      out.passMs = await earlier.evaluate(() => new Promise((resolve) => {
        const started = performance.now();
        window.earlierFiles.transaction("reference_files").objectStore("reference_files").openCursor().onsuccess = (event) => {
          if (event.target.result) event.target.result.continue();
          else resolve(Math.round(performance.now() - started));
        };
      }));
      await devtools.detach();
    }
    const { page: adopting, boot } = await openTab(context, { prepare: async (target) => { await withoutServerCopy(target); await slow(target); } });
    out.boot = boot;
    out.opened = await view(adopting);
    await stepTab(adopting, "customer");
    out.server = await serverFiles(adopting);
    check("ownFilesComeFirstInALargeStore", out.passMs >= 4000 && opensQuoteWithFiles(out.opened, quote) && allFiles(out.server), out);
  }));

  // A held copy ("Quote not saved") whose files are not loaded: the new quote it is saved as has them all, and the
  // quote it came from stays as it is.
  await scenarioStep("savedAsNewQuoteWithItsFiles", () => inBrowser(async (page, context, scope) => {
    await resetServerQuote();
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope, { pricingDraftVersion: false }));
    await holdEarlierStore(earlier);
    const { page: adopting } = await openTab(context);
    const out = result.savedAsNew = { opened: await view(adopting), versionBefore: (await serverQuote(adopting)).draft_version };
    await adopting.locator("#saveAsNewQuoteButton").click();
    await adopting.waitForFunction((id) => state.quoteSessionId !== id && !state.quoteSessionRestoreBusy && !appIsBusy()
      && document.querySelector("#excelGeneratingModal")?.classList.contains("is-ready"), quote, { timeout: 60000 });
    const newQuote = await adopting.evaluate(() => state.quoteSessionId);
    await picturesHere(adopting);
    out.open = await view(adopting);
    out.newQuoteFiles = await serverFiles(adopting, newQuote);
    out.sourceFiles = await serverFiles(adopting);
    out.versionAfter = (await serverQuote(adopting)).draft_version;
    check("savedAsNewQuoteWithItsFiles", newQuote !== quote && out.opened.filePayloads === 0 && allFiles(out.newQuoteFiles) && opensQuoteWithFiles(out.open, newQuote)
      && allFiles(out.sourceFiles) && out.versionAfter === out.versionBefore, out);
  }));

  // A quote whose reference file the server itself no longer holds has nothing there to keep: a file added to it is saved.
  await scenarioStep("newFileIsSavedBesideALostOne", () => inBrowser(async (page) => {
    await resetServerQuote();
    const lost = await serverQuote(page);
    const kept = lost.draft_files.filter((file) => file.file_role === "quote_company_logo");
    const damaged = await run.api(page, "POST", "/api/quote-sessions", { ...lost, expected_draft_version: lost.draft_version, draft_files: kept });
    const out = result.lostFile = { damaged: damaged.status, before: await serverFiles(page) };
    await refresh(page);
    await run.openDashboardQuote(page, quote);
    await page.locator("#imageInput").setInputFiles({ name: "added-render.png", mimeType: "image/png", buffer: await run.png(page, 320, 200) });
    await page.waitForFunction(() => state.images.length === 2 && !appIsBusy(), null, { timeout: 30000 });
    await stepTab(page, "customer");
    await refresh(page);
    await stepTab(page, "images");
    out.open = await view(page);
    out.after = await serverFiles(page);
    check("newFileIsSavedBesideALostOne", out.before.length === 1 && out.after.length === 2
      && out.after.some((file) => file.startsWith("reference:added-render")) && out.open.files === 2 && out.open.filePayloads === 1, out);
  }));

  // Another sign-in's file found only after the tab opened: what other tabs left goes, this tab keeps its quote.
  await scenarioStep("lateOtherSignInFilePurges", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    const { page: tab } = await openTab(context);
    await earlier.evaluate(({ otherTab, scope }) => {
      localStorage.setItem(`swooshz_quote_session_v2:${otherTab}`, JSON.stringify({ version: 1, browserRecoveryScope: scope, quoteSessionId: "", images: [] }));
      localStorage.setItem(`swooshz_tab_seen_v1:${otherTab}`, String(Date.now()));
    }, { otherTab, scope });
    await earlierBuildSaves(earlier, [plainFile("other-sign-in-file", "synthetic-other-sign-in")]);
    await holdEarlierStore(earlier);
    const boot = await refresh(tab);
    const otherTabKept = () => earlier.evaluate((id) => localStorage.getItem(`swooshz_quote_session_v2:${id}`) !== null, otherTab);
    const before = await otherTabKept();
    await releaseEarlierStore(earlier);
    let left = await earlierFileKeys(earlier);
    for (let waited = 0; left.length && waited < 60; waited += 1) {
      await tab.waitForTimeout(250);
      left = await earlierFileKeys(earlier);
    }
    // Another tab's copy is this person's own, so it stays.
    const kept = await otherTabKept();
    const again = await refresh(tab);
    result.latePurge = { boot, before, kept, left, again, refreshed: again === null ? null : await view(tab) };
    check("lateOtherSignInFilePurges", boot !== null && before && kept && left.length === 0, result.latePurge);
    check("latePurgeKeepsThisTabsQuote", boot !== null && Boolean(result.latePurge.refreshed)
      && opensQuoteWithFiles(result.latePurge.refreshed, quote), result.latePurge);
  }));

  result.failed = failed;
  if (failed.length) throw new Error("earlier build tab checks failed: " + JSON.stringify(failed));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
