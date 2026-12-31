// A quote's reference files and header logo count as saved only when the server confirmed that exact list (#209, PR 554
// G2 M2). Here the browser has lost its copy of the files and the page's read of the quote at load fails, so the page
// shows the files without their content and its saves hold the list back. Replacing or removing a file or the logo must
// still reach the server, whether the server answers the page's next read or only a later one. Only the app's own whole
// answer tells what the server holds: a web proxy's 404, a cut-off answer or none at all never empties the quote.
// Every check reads the server itself, and tells files apart by their content, not their names.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { signIn } from "./internal-password-browser-test.mjs";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import zlib from "node:zlib";
import { LogoutPage } from "./lib/logout-page.mjs";
import { SyntheticQuoteRun, duplicateQuote } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("saved-file-list");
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
// The checks run in four groups, each with its own server: "changes" (what staff changed), "answers" (what came back),
// "leaving" (the quote left, copied or opened again while an answer, a save or a file is still on its way) and "logout"
// (Logout pressed with a file change the server does not have yet).
const group = process.argv[2] || "changes";
let stepGroup = "changes";
const scenarioStep = async (name, body) => {
  if (stepGroup !== group || (process.argv[3] && process.argv[3] !== name)) return;
  try { await body(); } catch (error) { check(name, false, String(error?.message || error).slice(0, 600)); }
};

const contentOf = (dataUrl) => (dataUrl ? crypto.createHash("sha256").update(dataUrl.split(",")[1]).digest("hex") : "none");
const labels = new Map();
const label = (dataUrl) => labels.get(contentOf(dataUrl)) || (dataUrl ? "unknown" : "none");
const idle = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy()
  && !state.quoteSessionRestoreBusy && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
// What the message box says now, or "" with none open.
const saidNow = (page) => page.evaluate(() => (elements.excelGeneratingModal.hidden ? ""
  : elements.excelGeneratingTitle.textContent.trim() + ": " + elements.excelGeneratingMessage.textContent.trim()));
// Said once while a changed file waits for the server's files (#209 row 34).
const FILES_MAY_NOT_BE_SAVED = "Quote not saved: Any files or logo you added, replaced or removed may not be saved yet, because the files already saved with this quote could not be read. "
  + "Your other changes are saved. Keep this page open and try again. ";
// Staff close that message before they go on. Any other message stays, so a case that does not expect it fails.
const closeFilesNotice = async (page) => { if ((await saidNow(page)).startsWith(FILES_MAY_NOT_BE_SAVED)) await page.locator("#excelGeneratingCloseButton").click(); };
// Presses a button on the page. That message can also open just as it is pressed, when a save made meanwhile ends.
const press = async (page, selector) => {
  await closeFilesNotice(page);
  const button = page.locator(selector).first();
  await button.click({ timeout: 2000 }).catch(async () => { await closeFilesNotice(page); await button.click(); });
};
const openTab = async (page, panel) => {
  await press(page, `button[data-side-panel="${panel}"]`);
  await page.waitForFunction((name) => state.activeSidePanel === name && !appIsBusy(), panel, { timeout: 30000 });
};
const stepTab = async (page, panel) => { await openTab(page, panel); await idle(page); };
// What the page shows: each file by its name and whose content it has, and whether Quote Basis can be opened.
const view = async (page) => {
  const seen = await page.evaluate(() => ({ quote: state.quoteSessionId, files: state.images.map((image) => [image.name, image.data_url || ""]),
    logo: state.headerLogo ? state.headerLogo.data_url || "" : null, basisLocked: document.querySelector('button[data-side-panel="basis"]').disabled }));
  return { ...seen, files: seen.files.map(([name, dataUrl]) => `${name}=${label(dataUrl)}`), logo: seen.logo === null ? "no logo" : label(seen.logo) };
};
// A synthetic picture nobody else has: the seed makes its content, and the label names it in this report.
const picture = async (page, name, seed, width = 320, height = 200) => {
  const base64 = await page.evaluate(({ seed, width, height }) => {
    const canvas = document.createElement("canvas"); canvas.width = width; canvas.height = height;
    const context = canvas.getContext("2d"); const image = context.createImageData(width, height);
    let value = seed; for (let i = 0; i < image.data.length; i++) { value = (value * 1103515245 + 12345) & 0x7fffffff; image.data[i] = i % 4 === 3 ? 255 : value >> 23; }
    context.putImageData(image, 0, 0); return canvas.toDataURL("image/png").split(",")[1];
  }, { seed, width, height });
  labels.set(contentOf("," + base64), name);
  return { name: `${name}.png`, mimeType: "image/png", buffer: Buffer.from(base64, "base64") };
};
const addFile = async (page, name, seed) => {
  if (await page.evaluate(() => state.activeSidePanel) !== "images") await stepTab(page, "images");
  const count = await page.evaluate(() => state.images.length);
  await page.locator("#imageInput").setInputFiles(await picture(page, name, seed));
  await page.waitForFunction((count) => state.images.length === count + 1 && !appIsBusy(), count, { timeout: 30000 });
};
const removeFile = async (page, name) => {
  if (await page.evaluate(() => state.activeSidePanel) !== "images") await stepTab(page, "images");
  const index = await page.evaluate((name) => state.images.findIndex((image) => image.name === name), name);
  await press(page, `#fileList [data-remove-image="${index}"]`);
  await page.waitForFunction((name) => !state.images.some((image) => image.name === name) && !appIsBusy(), name, { timeout: 30000 });
};
const setLogo = async (page, name, seed) => {
  await stepTab(page, "quote_company");
  await page.locator("#headerLogoInput").setInputFiles(await picture(page, name, seed, 200, 80));
  await page.waitForFunction((name) => state.headerLogo?.name === `${name}.png` && state.headerLogo.data_url, name, { timeout: 30000 });
  await idle(page);
};
const toDashboard = async (page) => {
  await idle(page);
  await press(page, "#backToDashboardButton");
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 60000 });
};
const dialogTitle = (page) => page.evaluate(() => (document.querySelector("#excelGeneratingModal")?.classList.contains("is-open")
  ? document.querySelector("#excelGeneratingTitle")?.innerText.trim() : ""));
// Presses Back to Dashboard and says where that ends: "dashboard", or the title of the dialog that keeps the quote open.
// atOnce: without waiting for the save a change has just queued.
const pressBack = async (page, { atOnce = false } = {}) => {
  if (!atOnce) await idle(page);
  await press(page, "#backToDashboardButton");
  await page.waitForFunction(() => !appIsBusy() && (document.querySelector("#excelGeneratingModal")?.classList.contains("is-open")
    || state.activeAppView === "dashboard"), null, { timeout: 40000 });
  const title = await dialogTitle(page);
  if (title) await page.locator("#excelGeneratingCloseButton").click();
  return title || "dashboard";
};
// The browser's store loses its copy of these files (it dropped them or could not take them).
const loseStoredFiles = (page, lost) => page.evaluate(async (lost) => {
  const keys = [...state.images, state.headerLogo].filter((file) => lost.includes(file?.name)).map((file) => sessionFileRecordKey(file.session_file_key));
  const db = await openSessionFileDb();
  await new Promise((resolve, reject) => {
    const transaction = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readwrite");
    keys.forEach((key) => transaction.objectStore(QUOTE_SESSION_FILE_STORE_NAME).delete(key));
    transaction.oncomplete = resolve;
    transaction.onerror = () => reject(transaction.error);
  });
}, lost);
// Each whole-quote save this page sends: the number of files in its list, or null when it sends none.
const listsSentBy = (page) => {
  const lists = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/api/quote-sessions")) lists.push(request.postDataJSON().draft_files?.length ?? null);
  });
  return lists;
};

try {
  await run.start(scenario);
  // Two finished quotes, so every step opens, each with two reference files and a logo, as staff save them.
  const builder = await run.signedInPage();
  const built = async (prefix, seed) => {
    await run.buildToBasis(builder, { knownDetails: "Synthetic quote" });
    await run.tickOpenLines(builder);
    await run.confirm(builder);
    await idle(builder);
    const quote = await builder.evaluate(() => ({ id: state.quoteSessionId, file: state.images[0].name }));
    await removeFile(builder, quote.file);
    await addFile(builder, `${prefix}-first`, seed);
    await addFile(builder, `${prefix}-second`, seed + 1);
    await setLogo(builder, `${prefix}-logo`, seed + 2);
    await stepTab(builder, "customer");
    await toDashboard(builder);
    return quote.id;
  };
  const quote = await built("a", 11);
  const otherQuote = await built("b", 21);
  await builder.context().close();

  // Both quotes as the server holds them, put back before each case, so no case depends on another's saves. Quotes a case
  // made go: the Dashboard would show them before these two.
  const quotesDirectory = path.dirname(path.dirname(run.recordPath(quote)));
  const savedQuotesDirectory = path.join(run.runRoot, "saved-quotes");
  await fs.cp(quotesDirectory, savedQuotesDirectory, { recursive: true });
  const resetServerQuotes = async () => {
    for (const id of await fs.readdir(quotesDirectory)) {
      if (id.startsWith("quote-") && ![quote, otherQuote].includes(id)) await fs.rm(path.join(quotesDirectory, id), { recursive: true, force: true });
    }
    for (const id of [quote, otherQuote]) {
      await fs.rm(path.join(quotesDirectory, id), { recursive: true, force: true });
      await fs.cp(path.join(savedQuotesDirectory, id), path.join(quotesDirectory, id), { recursive: true });
    }
  };
  const serverQuote = async (page, id = quote) => (await (await page.request.get(run.server.baseUrl + "/api/quote-sessions/" + id)).json()).quote_session;
  // The server's own files: role or name, and whose content. Not the page's word for it.
  const serverFiles = async (page, id = quote) => ((await serverQuote(page, id)).draft_files || [])
    .map((file) => (file.file_role === "quote_company_logo" ? `logo=${label(file.data_url)}` : `${file.name}=${label(file.data_url)}`)).sort();
  const same = (actual, expected) => JSON.stringify(actual) === JSON.stringify([...expected].sort());
  const original = ["a-first.png=a-first", "a-second.png=a-second", "logo=a-logo"];
  const otherOriginal = ["b-first.png=b-first", "b-second.png=b-second", "logo=b-logo"];
  const atStart = { quote: await (async () => { const page = await run.signedInPage(); const files = [await serverFiles(page), await serverFiles(page, otherQuote)]; await page.context().close(); return files; })() };
  check("quotesAreSavedWithTheirFiles", same(atStart.quote[0], original) && same(atStart.quote[1], otherOriginal), atStart);

  let signIns = 0;
  const inBrowser = async (body) => {
    // Each case signs in: a restart keeps them within the server's sign-in limit for a minute.
    if (signIns && signIns % 3 === 0) await run.restartServer();
    signIns += 1;
    await resetServerQuotes();
    // An address of its own, for the app's limit of saves a minute.
    const page = await run.signedInPage({ address: `198.51.100.${10 + signIns}` });
    await idle(page);
    try { await body(page); } finally { await page.context().close(); }
  };
  // Opens the quote, then refreshes it with the browser's copy of these files gone (as when its store dropped them or
  // could not take them) and the page's reads of the quote failing until restored() is called or `reads` of them failed.
  const refreshWithoutFiles = async (page, { lost, reads = Infinity, id = quote }) => {
    await run.openDashboardQuote(page, id);
    const outage = { left: 0, restored() { this.left = 0; } };
    await page.route("**/api/quote-sessions/" + id, (route) => {
      if (route.request().method() !== "GET" || outage.left <= 0) return route.fallback();
      outage.left -= 1;
      return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ status: "error", errors: ["Synthetic outage"] }) });
    });
    await page.evaluate(async () => {
      saveSessionState();
      await persistSessionFiles(sessionFileRecordsFromDraft());
    });
    await loseStoredFiles(page, lost);
    outage.left = reads;
    await page.reload();
    await idle(page);
    return outage;
  };
  const allLost = ["a-first.png", "a-second.png", "a-logo.png"];
  const withoutContent = ["a-first.png=none", "a-second.png=none"];
  // The same quote opened on another computer.
  const onAnotherComputer = async (id = quote) => {
    const page = await run.signedInPage();
    await idle(page);
    try { await run.openDashboardQuote(page, id); return await view(page); } finally { await page.context().close(); }
  };

  // A quote opened and left as it is: no save is sent, so its files are not sent again and its version stays.
  await scenarioStep("unchangedReopenSendsNothing", () => inBrowser(async (page) => {
    const before = (await serverQuote(page)).draft_version;
    const sent = listsSentBy(page);
    await run.openDashboardQuote(page, quote);
    for (const panel of ["customer", "images", "quote_company"]) await stepTab(page, panel);
    await toDashboard(page);
    result.unchanged = { sent, versionKept: (await serverQuote(page)).draft_version === before, server: await serverFiles(page) };
    check("unchangedReopenSendsNothing", sent.length === 0 && result.unchanged.versionKept && same(result.unchanged.server, original), result.unchanged);
  }));

  // Nothing changed after the failed load: the saves keep every file the server has, however long it does not answer.
  await scenarioStep("savesWithoutContentKeepTheServersFiles", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    const out = result.keepsFiles = { opened: await view(page) };
    const sent = out.sent = listsSentBy(page);
    await stepTab(page, "customer");
    await stepTab(page, "images");
    out.server = await serverFiles(page);
    check("savesWithoutContentKeepTheServersFiles", same(out.opened.files, withoutContent) && out.opened.logo === "none"
      && sent.length > 0 && sent.every((files) => files === null) && same(out.server, original), out);
  }));

  // Replaced and then removed, with a save between: the page's later reads answer, or none ever does.
  const replaced = ["new-render.png=new-render", "logo=new-logo"];
  for (const [name, reads] of [["replacedFilesAreSaved", 1], ["replacedFilesAreSavedWhileReadsFail", Infinity]]) {
    await scenarioStep(name, () => inBrowser(async (page) => {
      await refreshWithoutFiles(page, { lost: allLost, reads });
      const out = result[name] = { opened: await view(page) };
      out.sent = listsSentBy(page);
      await setLogo(page, "new-logo", 99);
      await addFile(page, "new-render", 41);
      await stepTab(page, "customer");
      out.serverMidway = await serverFiles(page);
      await removeFile(page, "a-first.png");
      await removeFile(page, "a-second.png");
      await stepTab(page, "customer");
      out.server = await serverFiles(page);
      out.elsewhere = await onAnotherComputer();
      check(name, same(out.opened.files, withoutContent) && same(out.server, replaced)
        && same(out.elsewhere.files, ["new-render.png=new-render"]) && out.elsewhere.logo === "new-logo" && !out.elsewhere.basisLocked, out);
    }));
  }

  // Only removed: the file stays gone, on the server and when the quote is opened again in the same tab.
  await scenarioStep("removedFileStaysRemoved", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: ["a-first.png"] });
    const out = result.removed = { opened: await view(page) };
    await stepTab(page, "customer");
    await removeFile(page, "a-first.png");
    await stepTab(page, "customer");
    out.server = await serverFiles(page);
    await page.unroute("**/api/quote-sessions/" + quote);
    await toDashboard(page);
    await run.openDashboardQuote(page, quote);
    out.reopened = await view(page);
    check("removedFileStaysRemoved", same(out.opened.files, ["a-first.png=none", "a-second.png=a-second"])
      && same(out.server, ["a-second.png=a-second", "logo=a-logo"]) && same(out.reopened.files, ["a-second.png=a-second"]), out);
  }));

  // One of two lost files removed, the other still there: the server is asked again, so the removal is saved and the
  // file that stays keeps its content.
  await scenarioStep("removedBesideAFileStillMissing", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    const out = result.removedBeside = { opened: await view(page) };
    await removeFile(page, "a-first.png");
    await stepTab(page, "customer");
    out.server = await serverFiles(page);
    out.open = await view(page);
    check("removedBesideAFileStillMissing", same(out.opened.files, withoutContent) && same(out.server, ["a-second.png=a-second", "logo=a-logo"])
      && same(out.open.files, ["a-second.png=a-second"]) && out.open.logo === "a-logo", out);
  }));

  // A new logo, or a new file, while the other files are still not loaded: it is saved beside them.
  await scenarioStep("replacedLogoIsSaved", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    const out = result.replacedLogo = { opened: await view(page) };
    await setLogo(page, "new-logo", 99);
    await stepTab(page, "customer");
    out.server = await serverFiles(page);
    check("replacedLogoIsSaved", out.opened.logo === "none" && same(out.server, [...original.slice(0, 2), "logo=new-logo"]), out);
  }));

  // The server answers no read until after the change was saved without its list: the change is still owed, so the quote
  // is not left for the Dashboard before it is sent, and leaving it then sends it.
  await scenarioStep("addedFileIsSavedOnceTheServerAnswers", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    const out = result.addedLate = { opened: await view(page) };
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    out.serverMidway = await serverFiles(page);
    // Back to Dashboard while the file cannot be saved keeps it on the page and says so.
    out.leaving = await pressBack(page);
    outage.restored();
    await toDashboard(page);
    out.server = await serverFiles(page);
    await run.openDashboardQuote(page, quote);
    out.reopened = await view(page);
    check("addedFileIsSavedOnceTheServerAnswers", out.leaving === "Quote not saved" && same(out.serverMidway, original) && same(out.server, [...original, "new-render.png=new-render"])
      && same(out.reopened.files, [...original.slice(0, 2), "new-render.png=new-render"]), out);
  }));

  // The same, refreshed before the list could be sent, after another computer saved the quote: the tab's copy holds a
  // file only this page has, so it is kept and staff are asked, instead of being replaced unseen. A refresh and a save
  // before that, while the server still answers no read, change nothing: the file is still owed.
  await scenarioStep("addedFileIsNotDroppedByARefresh", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    const out = result.refreshed = {};
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    await page.reload();
    await idle(page);
    out.refreshedInTheOutage = await view(page);
    await stepTab(page, "images");
    await stepTab(page, "customer");
    const other = await run.signedInPage();
    await idle(other);
    await run.openDashboardQuote(other, quote);
    await addFile(other, "other-render", 61);
    await stepTab(other, "customer");
    await other.context().close();
    outage.restored();
    await page.reload();
    await idle(page);
    out.open = await view(page);
    out.dialog = await dialogTitle(page);
    out.server = await serverFiles(page);
    check("addedFileIsNotDroppedByARefresh", out.open.files.includes("new-render.png=new-render") && out.dialog === "Quote not saved"
      && same(out.server, [...original, "other-render.png=other-render"]), out);
  }));

  // A second quote opened and changed after one whose list was held back: each quote keeps its own files and changes.
  await scenarioStep("eachQuoteKeepsItsOwnFiles", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    const out = result.twoQuotes = {};
    await stepTab(page, "customer");
    await toDashboard(page);
    await run.openDashboardQuote(page, otherQuote);
    await removeFile(page, "b-first.png");
    await stepTab(page, "customer");
    await toDashboard(page);
    out.afterOther = [await serverFiles(page), await serverFiles(page, otherQuote)];
    await page.unroute("**/api/quote-sessions/" + quote);
    await run.openDashboardQuote(page, quote);
    await removeFile(page, "a-second.png");
    await stepTab(page, "customer");
    out.atEnd = [await serverFiles(page), await serverFiles(page, otherQuote)];
    const otherChanged = ["b-second.png=b-second", "logo=b-logo"];
    check("eachQuoteKeepsItsOwnFiles", same(out.afterOther[0], original) && same(out.afterOther[1], otherChanged)
      && same(out.atEnd[0], ["a-first.png=a-first", "logo=a-logo"]) && same(out.atEnd[1], otherChanged), out);
  }));

  // Another computer saved the quote meanwhile: this page's list is refused and never counts as saved. The other
  // computer's files stay, and "Save as a new quote" holds what this page shows.
  await scenarioStep("refusedListIsNotCountedAsSaved", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: ["a-first.png"] });
    const out = result.stale = { opened: await view(page) };
    await stepTab(page, "customer");
    const other = await run.signedInPage();
    await idle(other);
    await run.openDashboardQuote(other, quote);
    await addFile(other, "other-render", 61);
    await stepTab(other, "customer");
    await other.context().close();
    const theirs = await serverFiles(page);
    const version = (await serverQuote(page)).draft_version;
    await removeFile(page, "a-first.png");
    await addFile(page, "new-render", 41);
    await openTab(page, "customer").catch(() => {});
    await page.waitForFunction(() => document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Quote not saved"
      && document.querySelector("#excelGeneratingModal")?.classList.contains("is-open"), null, { timeout: 30000 });
    out.afterRefusal = await serverFiles(page);
    out.countsAsSaved = await page.evaluate(() => draftFileContents.listIsConfirmed(state.quoteSessionId, sessionFileRecordsFromDraft()));
    outage.restored();
    await page.locator("#saveAsNewQuoteButton").click();
    await page.waitForFunction((id) => document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Saved as a new quote"
      && state.quoteSessionId && state.quoteSessionId !== id && !appIsBusy(), quote, { timeout: 90000 });
    const copy = await page.evaluate(() => state.quoteSessionId);
    out.copy = await serverFiles(page, copy);
    out.theirs = theirs;
    check("refusedListIsNotCountedAsSaved", same(theirs, [...original, "other-render.png=other-render"]) && same(out.afterRefusal, theirs)
      && out.countsAsSaved === false && same(await serverFiles(page), theirs) && (await serverQuote(page)).draft_version === version
      && same(out.copy, ["a-second.png=a-second", "new-render.png=new-render", "logo=a-logo"]), out);
  }));

  // The sign-in ends before a new logo is saved. The new sign-in restores the tab's own work without the lost file and
  // the page's first read fails again, then saves the quote on its way to the Dashboard: the new logo must be in that
  // save, as opening the quote takes the server's files. A file removed then stays gone after Logout and a new sign-in.
  await scenarioStep("changesAreSavedAfterSigningInAgain", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: ["a-first.png", "a-logo.png"] });
    const out = result.signedInAgain = {};
    await stepTab(page, "quote_company");
    await page.context().clearCookies();
    // Saving the new logo finds the sign-in gone: the page keeps its work in this tab and asks for a new sign-in.
    await page.locator("#headerLogoInput").setInputFiles(await picture(page, "new-logo", 99, 200, 80));
    await page.waitForURL(/login/, { timeout: 30000 });
    outage.left = 1;
    await signIn(page, run.server.baseUrl);
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy() && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
    await idle(page);
    out.readsLeftToFail = outage.left;
    out.server = await serverFiles(page);
    await run.openDashboardQuote(page, quote);
    out.reopened = await view(page);
    await removeFile(page, "a-first.png");
    await stepTab(page, "customer");
    out.serverAfterRemoval = await serverFiles(page);
    await page.locator("#topbarLogoutLink").click();
    await page.waitForURL(/signed-out|login/, { timeout: 30000 });
    await signIn(page, run.server.baseUrl);
    await idle(page);
    await run.openDashboardQuote(page, quote);
    out.afterLogout = await view(page);
    check("changesAreSavedAfterSigningInAgain", out.readsLeftToFail === 0 && same(out.server, [...original.slice(0, 2), "logo=new-logo"])
      && same(out.reopened.files, original.slice(0, 2)) && out.reopened.logo === "new-logo"
      && same(out.serverAfterRemoval, ["a-second.png=a-second", "logo=new-logo"]) && same(out.afterLogout.files, ["a-second.png=a-second"])
      && out.afterLogout.logo === "new-logo" && !out.afterLogout.basisLocked, out);
  }));

  stepGroup = "answers";
  const oneQuote = "**/api/quote-sessions/" + quote;
  // What a web proxy answers when no app is behind it, as during a restart.
  const proxyNotFound = { status: 404, contentType: "text/plain; charset=utf-8", body: "404 page not found\n" };
  // The page's next reads of the quote get these answers, one each; after them the server answers again.
  const answerReadsWith = async (page, answers) => {
    await page.route(oneQuote, (route) => (route.request().method() === "GET" && answers.length ? route.fulfill(answers.shift()) : route.fallback()));
    return answers;
  };
  // Counts the page's reads of the quote.
  const readsOf = (page) => {
    const reads = { count: 0 };
    page.on("request", (request) => { if (request.method() === "GET" && request.url().endsWith("/api/quote-sessions/" + quote)) reads.count += 1; });
    return reads;
  };
  // A change of words only, saved soon after it is typed and by the next step tab at the latest.
  const saveTitle = async (page, title) => {
    if (await page.evaluate(() => state.activeSidePanel) !== "customer") await stepTab(page, "customer");
    await page.locator("#projectTitleEditor").fill(title);
    await stepTab(page, "images");
    await stepTab(page, "customer");
  };

  // PR 568 G2 H1: one read gets a web proxy's 404. Staff change nothing, so the quote keeps every file.
  await scenarioStep("aProxysNotFoundKeepsTheFiles", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    const left = await answerReadsWith(page, [proxyNotFound]);
    const out = result.proxyNotFound = { opened: await view(page) };
    await stepTab(page, "customer");
    await stepTab(page, "images");
    out.answersLeft = left.length;
    out.server = await serverFiles(page);
    out.elsewhere = await onAnotherComputer();
    check("aProxysNotFoundKeepsTheFiles", same(out.opened.files, withoutContent) && out.answersLeft === 0 && same(out.server, original)
      && same(out.elsewhere.files, original.slice(0, 2)) && out.elsewhere.logo === "a-logo" && !out.elsewhere.basisLocked, out);
  }));

  // The same 404 answers every request for quotes, reads and saves, while the app restarts; then the server is back.
  await scenarioStep("aRestartBehindAProxyKeepsTheFiles", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 0 });
    await loseStoredFiles(page, allLost);
    let down = true;
    await page.route((url) => url.pathname.startsWith("/api/quote-sessions"), (route) => (down ? route.fulfill(proxyNotFound) : route.fallback()));
    await page.reload();
    await idle(page);
    const out = result.proxyRestart = { opened: await view(page) };
    await openTab(page, "customer").catch(() => {});
    await idle(page);
    if (await dialogTitle(page)) await page.locator("#excelGeneratingCloseButton").click();
    down = false;
    await stepTab(page, "images");
    await stepTab(page, "customer");
    out.server = await serverFiles(page);
    out.leaving = await pressBack(page);
    check("aRestartBehindAProxyKeepsTheFiles", same(out.opened.files, withoutContent) && same(out.server, original) && out.leaving === "dashboard", out);
  }));

  // Any other answer that is not the app's own whole one says nothing about the files either, and does not make the page
  // forget a file added meanwhile: that goes once the server answers.
  await scenarioStep("anUnreadableAnswerIsNoAnswer", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    const json = (status, value) => ({ status, contentType: "application/json", body: typeof value === "string" ? value : JSON.stringify(value) });
    const saved = await serverQuote(page);
    const answers = {
      errorPage: { status: 404, contentType: "text/html", body: "<!doctype html><title>404</title><p>Not found</p>" },
      anotherServicesNotFound: json(404, { message: "Not found" }),
      emptyNotFound: { status: 404, body: "" },
      signInPage: { status: 200, contentType: "text/html", body: "<!doctype html><title>Network sign-in</title>" },
      cutOff: json(200, JSON.stringify({ quote_session: saved }).slice(0, 400)),
      noFileList: json(200, { quote_session: { ...saved, draft_files: undefined } }),
      fileWithoutContent: json(200, { quote_session: { ...saved, draft_files: saved.draft_files.map((file) => ({ ...file, data_url: "" })) } }),
      anotherQuote: json(200, { quote_session: { ...saved, session_id: otherQuote, draft_files: [] } }),
      badGateway: { status: 502, contentType: "text/html", body: "<h1>Bad Gateway</h1>" },
    };
    const left = await answerReadsWith(page, []);
    const out = result.unreadable = { after: {} };
    // Enough for every read of one step: its words are saved soon after they are typed, and again by the step tabs.
    const each = 5;
    for (const [name, answer] of Object.entries(answers)) {
      left.push(...Array(each).fill(answer));
      // The same page is saved once, so each step has new words.
      await saveTitle(page, "Synthetic Project " + name);
      const { customer_summary: summary } = await serverQuote(page);
      out.after[name] = [left.length, summary.project_name, await serverFiles(page)];
      left.length = 0;
    }
    // From before the file is added: opening Upload for it reads the quote too.
    for (let round = 0; round < 3; round += 1) left.push(answers.cutOff, answers.errorPage, answers.fileWithoutContent, answers.anotherServicesNotFound);
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    out.leaving = await pressBack(page);
    out.unanswered = [left.length, await serverFiles(page)];
    left.length = 0;
    out.leavingAgain = await pressBack(page);
    out.server = await serverFiles(page);
    check("anUnreadableAnswerIsNoAnswer", Object.entries(out.after).every(([name, [unused, title, files]]) => unused > 0 && unused < each
      && title === "Synthetic Project " + name && same(files, original))
      && out.leaving === "Quote not saved" && same(out.unanswered[1], original) && out.leavingAgain === "dashboard"
      && same(out.server, [...original, "new-render.png=new-render"]), out);
  }));

  // PR 568 G2 M1. In an outage staff took a file out and added one the browser could not keep. The server answers from the
  // refresh on: it holds a file the page does not name, and lacks one the page names. What staff add is saved, the file
  // they took out goes, the quote can be left, and no save asks the server again.
  await scenarioStep("aFileAddedBesideALostOneIsSaved", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await removeFile(page, "a-first.png");
    await addFile(page, "n1", 41);
    await stepTab(page, "customer");
    await loseStoredFiles(page, ["n1.png"]);
    outage.restored();
    await page.reload();
    await idle(page);
    const out = result.besideALostOne = { opened: await view(page) };
    const reads = readsOf(page);
    await addFile(page, "n1b", 42);
    await stepTab(page, "customer");
    out.server = await serverFiles(page);
    await saveTitle(page, "Synthetic Project two");
    await saveTitle(page, "Synthetic Project three");
    out.title = (await serverQuote(page)).customer_summary.project_name;
    out.leaving = await pressBack(page);
    out.reads = reads.count;
    const expected = ["a-second.png=a-second", "logo=a-logo", "n1b.png=n1b"];
    check("aFileAddedBesideALostOneIsSaved", same(out.opened.files, ["a-second.png=a-second", "n1.png=none"]) && same(out.server, expected)
      && out.leaving === "dashboard" && out.reads === 0 && out.title === "Synthetic Project three" && same(await serverFiles(page), expected), out);
  }));

  // The same with the file added before the refresh: it is still owed after it, so leaving the quote saves it.
  await scenarioStep("aFileAddedBeforeTheRefreshIsSaved", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await removeFile(page, "a-first.png");
    await addFile(page, "n1", 41);
    await addFile(page, "n2", 42);
    await stepTab(page, "customer");
    await loseStoredFiles(page, ["n2.png"]);
    outage.restored();
    await page.reload();
    await idle(page);
    const out = result.beforeTheRefresh = { opened: await view(page) };
    out.leaving = await pressBack(page);
    out.server = await serverFiles(page);
    await run.openDashboardQuote(page, quote);
    out.reopened = await view(page);
    check("aFileAddedBeforeTheRefreshIsSaved", same(out.opened.files, ["a-second.png=a-second", "n1.png=n1", "n2.png=none"]) && out.leaving === "dashboard"
      && same(out.server, ["a-second.png=a-second", "logo=a-logo", "n1.png=n1"]) && same(out.reopened.files, ["a-second.png=a-second", "n1.png=n1", "n2.png=none"]), out);
  }));

  // Another computer opens the quote while the change is owed here: a file added there is saved, and the file taken out
  // here is still there under its own name, never under the new files' names.
  await scenarioStep("aFileAddedElsewhereMeanwhileIsSaved", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    await removeFile(page, "a-first.png");
    await addFile(page, "n1", 41);
    await addFile(page, "n2", 42);
    await stepTab(page, "customer");
    const other = await run.signedInPage();
    await idle(other);
    await run.openDashboardQuote(other, quote);
    const out = result.elsewhere = { opened: await view(other) };
    await addFile(other, "n2b", 43);
    await stepTab(other, "customer");
    out.leaving = await pressBack(other);
    out.server = await serverFiles(other);
    await other.context().close();
    check("aFileAddedElsewhereMeanwhileIsSaved", same([...out.opened.files].sort(), ["a-first.png=a-first", "a-second.png=a-second", "n1.png=none", "n2.png=none"])
      && out.leaving === "dashboard" && same(out.server, [...original, "n2b.png=n2b"]), out);
  }));

  // The same for the logo: the new one is only on the first computer, so the server keeps the old one until it gets another.
  await scenarioStep("theOldLogoStaysUntilANewOneArrives", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    await setLogo(page, "new-logo", 99);
    await stepTab(page, "customer");
    const other = await run.signedInPage();
    await idle(other);
    await run.openDashboardQuote(other, quote);
    const out = result.oldLogo = { opened: await view(other) };
    await stepTab(other, "customer");
    out.afterOpening = await serverFiles(other);
    await addFile(other, "n1", 41);
    await stepTab(other, "customer");
    out.afterFile = await serverFiles(other);
    await setLogo(other, "other-logo", 98);
    out.leaving = await pressBack(other);
    out.server = await serverFiles(other);
    await other.context().close();
    check("theOldLogoStaysUntilANewOneArrives", out.opened.logo === "none" && same(out.afterOpening, original) && same(out.afterFile, [...original, "n1.png=n1"])
      && out.leaving === "dashboard" && same(out.server, [...original.slice(0, 2), "n1.png=n1", "logo=other-logo"]), out);
  }));

  // A file taken out and added again has a new key, and the browser lost it: the server still has its content.
  await scenarioStep("aFileAddedAgainGetsItsContentBack", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await removeFile(page, "a-first.png");
    await addFile(page, "a-first", 11);
    await stepTab(page, "customer");
    await loseStoredFiles(page, ["a-first.png"]);
    outage.restored();
    await page.reload();
    await idle(page);
    const out = result.addedAgain = { opened: await view(page) };
    out.leaving = await pressBack(page);
    out.server = await serverFiles(page);
    check("aFileAddedAgainGetsItsContentBack", same([...out.opened.files].sort(), original.slice(0, 2)) && out.leaving === "dashboard" && same(out.server, original), out);
  }));

  // PR 568 G2 L1: the server never ends its answer. The save goes on without the files, and the server keeps them.
  await scenarioStep("aReadThatNeverEndsDoesNotHoldTheSave", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    await page.route(oneQuote, (route) => (route.request().method() === "GET" ? undefined : route.fallback()));
    const out = result.endlessRead = {};
    const started = Date.now();
    await page.locator('button[data-side-panel="customer"]').first().click();
    await page.locator("#projectTitleEditor").fill("Synthetic Project two");
    out.leaving = await pressBack(page);
    out.seconds = Math.round((Date.now() - started) / 1000);
    out.title = (await serverQuote(page)).customer_summary.project_name;
    out.server = await serverFiles(page);
    check("aReadThatNeverEndsDoesNotHoldTheSave", out.leaving === "dashboard" && out.seconds < 30 && out.title === "Synthetic Project two" && same(out.server, original), out);
  }));

  // The answer comes after the save went on: an added file waits for it on the page, then goes with the next save. The
  // page asks once, however many saves wait.
  await scenarioStep("aLateAnswerIsStillUsed", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    let answer = null;
    const answered = new Promise((resolve) => { answer = resolve; });
    await page.route(oneQuote, async (route) => {
      if (route.request().method() === "GET") await answered;
      return route.fallback();
    });
    const reads = readsOf(page);
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    const out = result.lateAnswer = { leaving: await pressBack(page), readsWhileWaiting: reads.count };
    out.serverMidway = await serverFiles(page);
    answer();
    await page.waitForFunction(() => state.images.every((image) => image.data_url) && state.headerLogo.data_url, null, { timeout: 30000 });
    out.leavingAgain = await pressBack(page);
    out.server = await serverFiles(page);
    check("aLateAnswerIsStillUsed", out.leaving === "Quote not saved" && same(out.serverMidway, original) && out.readsWhileWaiting === 1 && out.leavingAgain === "dashboard"
      && same(out.server, [...original, "new-render.png=new-render"]), out);
  }));

  // PR 568 G2 L6: every read of the quote takes longer than the read's first limit. A later read still gets the files and
  // the change is saved, with no refresh; Back to Dashboard says "Quote not saved" until then. Both limits are shortened here.
  await scenarioStep("aReadSlowerThanItsLimitStillSaves", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    await page.evaluate(() => { draftFileContents.readLimitMs = 1000; draftFileContents.saveWaitMs = 400; });
    await page.route(oneQuote, async (route) => {
      if (route.request().method() === "GET") await new Promise((resolve) => setTimeout(resolve, 1600));
      return route.fallback().catch(() => {});
    });
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    const out = result.slowerThanTheLimit = { leaving: [] };
    for (let press = 0; press < 5 && out.leaving.at(-1) !== "dashboard"; press += 1) {
      out.leaving.push(await pressBack(page));
      await page.waitForFunction(() => !draftFileContents.listIsOwed() && !appIsBusy(), null, { timeout: 6000 }).catch(() => {});
    }
    out.server = await serverFiles(page);
    check("aReadSlowerThanItsLimitStillSaves", out.leaving.at(-1) === "dashboard"
      && same(out.server, [...original, "new-render.png=new-render"]), out);
  }));

  // #209 row 34: a save that goes through without the changed files says so, once; Back to Dashboard gives the same reason.
  // The message closes by itself when the files are saved. The server refuses the reads here.
  await scenarioStep("aFileListHeldBackIsSaidOnce", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    const said = () => saidNow(page);
    const close = async () => { if (await said()) await page.locator("#excelGeneratingCloseButton").click(); };
    const out = result.heldBackList = {};
    await stepTab(page, "customer");
    await saveTitle(page, "Synthetic words only");
    out.wordsOnly = await said();
    await addFile(page, "new-render", 41);
    await idle(page);
    out.first = await said();
    await close();
    await saveTitle(page, "Synthetic words after a file");
    out.again = await said();
    out.midway = await serverFiles(page);
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => !appIsBusy() && !elements.excelGeneratingModal.hidden, null, { timeout: 40000 });
    out.back = await said();
    outage.restored();
    await page.evaluate(() => keepQuoteChange());
    await idle(page);
    out.saved = await said();
    out.server = await serverFiles(page);
    const words = FILES_MAY_NOT_BE_SAVED + "Code: INTERNAL_ERROR.";
    check("aFileListHeldBackIsSaidOnce", out.wordsOnly === "" && out.first === words && out.again === "" && same(out.midway, original) && out.back === words
      && out.saved === "" && same(out.server, [...original, "new-render.png=new-render"]), out);
  }));

  // Back to Dashboard says so while another box is open: it waits for that box. A save of other words does not end it, and
  // once the files are saved it is not shown at all.
  await scenarioStep("aHeldBackListIsStillSaidAfterAnotherBox", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    const out = result.saidAfterAnotherBox = {};
    const backBesideABox = async () => {
      await closeFilesNotice(page);
      await page.evaluate(() => { elements.backToDashboardButton.click(); state.profileNameMode = "save"; renderProfileNameModal(); });
      await page.waitForFunction(() => elements.dashboardLoadingModal.hidden && !appIsBusy(), null, { timeout: 40000 });
      return saidNow(page);
    };
    const closeBox = async () => {
      await page.keyboard.press("Escape");
      await page.waitForFunction(() => elements.profileNameModal.hidden, null, { timeout: 5000 });
      await page.waitForTimeout(150);
      return saidNow(page);
    };
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    out.beside = await backBesideABox();
    await page.locator("#projectTitleEditor").fill("Synthetic words beside a box");
    await idle(page);
    out.title = (await serverQuote(page)).customer_summary.project_name;
    out.after = await closeBox();
    out.besideAgain = await backBesideABox();
    outage.restored();
    await page.evaluate(() => keepQuoteChange());
    await idle(page);
    out.saved = await closeBox();
    out.server = await serverFiles(page);
    check("aHeldBackListIsStillSaidAfterAnotherBox", out.beside === "" && out.title === "Synthetic words beside a box" && out.after.startsWith(FILES_MAY_NOT_BE_SAVED)
      && out.besideAgain === "" && out.saved === "" && same(out.server, [...original, "new-render.png=new-render"]), out);
  }));

  // The same when only words changed, just before a refresh: this page then cannot tell which files the server has, so the
  // message does not claim that a file changed. The words go to the server right after the refresh, so it is said there, once.
  await scenarioStep("wordsChangedBeforeARefreshAreNotCalledAFile", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    await stepTab(page, "customer");
    await page.locator("#projectTitleEditor").fill("Synthetic words before a refresh");
    await page.reload();
    await idle(page);
    const out = result.wordsBeforeARefresh = { atOnce: await saidNow(page) };
    await stepTab(page, "customer");
    out.said = await saidNow(page);
    out.title = (await serverQuote(page)).customer_summary.project_name;
    out.server = await serverFiles(page);
    check("wordsChangedBeforeARefreshAreNotCalledAFile", out.atOnce === FILES_MAY_NOT_BE_SAVED + "Code: INTERNAL_ERROR." && out.said === ""
      && out.title === "Synthetic words before a refresh" && same(out.server, original), out);
  }));

  // The message says that everything else is saved. A read that ends without an answer while a slow save is still on its
  // way waits with it until that save is through. The limits are shortened here.
  await scenarioStep("aHeldBackListIsSaidOnlyOnceTheRestIsSaved", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    await page.evaluate(() => { draftFileContents.readLimitMs = 6000; draftFileContents.saveWaitMs = 100; });
    await page.route("**/api/quote-sessions/" + quote, (route) => (route.request().method() === "GET" ? undefined : route.fallback()));
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    let release = null;
    const held = new Promise((resolve) => { release = resolve; });
    await page.route("**/api/quote-sessions", async (route) => { if (route.request().method() === "POST") await held; await route.fallback(); });
    await page.locator("#projectTitleEditor").fill("Synthetic words on their way");
    const out = result.saidOnceSaved = { reading: await page.evaluate(() => Boolean(draftFileContents.reading)) };
    await page.waitForFunction(() => !draftFileContents.reading, null, { timeout: 30000 });
    out.onTheWay = await saidNow(page);
    release();
    await page.waitForFunction(() => !elements.excelGeneratingModal.hidden, null, { timeout: 30000 });
    out.saved = await saidNow(page);
    out.title = (await (await page.context().request.get(run.server.baseUrl + "/api/quote-sessions/" + quote)).json()).quote_session.customer_summary.project_name;
    check("aHeldBackListIsSaidOnlyOnceTheRestIsSaved", out.reading && out.onTheWay === "" && out.saved.startsWith(FILES_MAY_NOT_BE_SAVED)
      && out.title === "Synthetic words on their way", out);
  }));

  // The longer time is for the quote whose reads were stopped: the next quote opened in this tab starts at the first limit
  // again. Its answer came without its file list, so its save asks for the files too. The limits are shortened here.
  await scenarioStep("aSlowQuoteDoesNotSlowTheNext", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    await page.evaluate(() => {
      draftFileContents.readLimitMs = 300;
      draftFileContents.saveWaitMs = 100;
      window.readLimits = [];
      const timeout = AbortSignal.timeout.bind(AbortSignal);
      AbortSignal.timeout = (limit) => { window.readLimits.push(limit); return timeout(limit); };
    });
    const neverAnswered = (route) => (route.request().method() === "GET" ? undefined : route.fallback());
    await page.route(oneQuote, neverAnswered);
    const limitsAfter = async (title) => {
      await page.evaluate(() => { window.readLimits = []; });
      await saveTitle(page, title);
      await page.waitForFunction(() => window.readLimits.length && !draftFileContents.reading && !appIsBusy(), null, { timeout: 30000 });
      return page.evaluate(() => window.readLimits);
    };
    const out = result.nextQuoteLimit = { first: [...await limitsAfter("Synthetic slow one"), ...await limitsAfter("Synthetic slow two")] };
    await toDashboard(page);
    const next = "**/api/quote-sessions/" + otherQuote;
    let opened = false;
    await page.route(next, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      if (opened) return undefined;
      opened = true;
      const response = await route.fetch();
      const body = await response.json();
      delete body.quote_session.draft_files;
      return route.fulfill({ response, json: body });
    });
    await run.openDashboardQuote(page, otherQuote);
    out.next = await limitsAfter("Synthetic next quote");
    check("aSlowQuoteDoesNotSlowTheNext", Math.max(...out.first) > 300 && out.next[0] === 300, out);
  }));

  // PR 688 G2 L1: a quote's large files are fingerprinted as it opens without stopping the page. Their text is never walked
  // one character object at a time (about 15 times slower than reading its character codes), and one file is done before
  // the next starts, so the page answers in between and holds one file's bytes at a time. Counted, not timed, so a busy
  // computer changes nothing. The fingerprints are the ones Node works out from the files themselves.
  await scenarioStep("largeFilesOpenWithoutStoppingThePage", () => inBrowser(async (page) => {
    await run.openDashboardQuote(page, quote);
    await stepTab(page, "images");
    const files = [];
    for (const [name, seed] of [["large-one", 61], ["large-two", 62]]) {
      const file = await picture(page, name, seed, 1100, 900);
      files.push(file);
      await page.locator("#imageInput").setInputFiles(file);
      await page.waitForFunction((name) => state.images.some((image) => image.name === name) && !appIsBusy(), file.name, { timeout: 30000 });
    }
    await toDashboard(page);
    const other = await run.signedInPage();
    await idle(other);
    await other.evaluate(() => {
      const large = 100000;
      const work = window.fileWork = { walked: 0, digests: 0, running: 0, atOnce: 0 };
      const walk = String.prototype[Symbol.iterator];
      Object.defineProperty(String.prototype, Symbol.iterator, { configurable: true, writable: true,
        value() { if (this.length > large) work.walked += 1; return walk.call(this); } });
      const { digest } = SubtleCrypto.prototype;
      SubtleCrypto.prototype.digest = async function counted(algorithm, data) {
        if (data.byteLength <= large) return digest.call(this, algorithm, data);
        work.digests += 1;
        work.running += 1;
        work.atOnce = Math.max(work.atOnce, work.running);
        try { return await digest.call(this, algorithm, data); } finally { work.running -= 1; }
      };
    });
    await run.openDashboardQuote(other, quote);
    const seen = await other.evaluate(() => ({ work: window.fileWork,
      prints: Object.fromEntries(state.images.map((image) => [image.name, image.content_fingerprint])) }));
    await other.context().close();
    const expected = Object.fromEntries(files.map((file) => [file.name, "sha256:" + crypto.createHash("sha256").update(file.buffer).digest("hex")]));
    const out = result.largeFiles = { sizes: files.map((file) => file.buffer.length), ...seen, expected };
    check("largeFilesOpenWithoutStoppingThePage", out.sizes.every((size) => size > 1000000) && seen.work.walked === 0 && seen.work.digests >= 2
      && seen.work.atOnce === 1 && files.every((file) => seen.prints[file.name] === expected[file.name]), out);
  }));

  // PR 568 G2 L4: a file replaced by another of the same name, type and byte size while the change is owed. Another
  // computer that opens or duplicates the quote meanwhile never shows or saves the old file's content under it.
  const sameSizeAs = (target, file, name) => {
    // A text chunk after the picture's header brings it to the target's size; the picture itself is unchanged.
    const data = Buffer.alloc(target.buffer.length - file.buffer.length - 12, 0x20);
    data.write("Comment\0", 0, "latin1");
    const type = Buffer.from("tEXt", "latin1");
    const length = Buffer.alloc(4); length.writeUInt32BE(data.length);
    const crc = Buffer.alloc(4); crc.writeUInt32BE(zlib.crc32(Buffer.concat([type, data])));
    const buffer = Buffer.concat([file.buffer.subarray(0, 33), length, type, data, crc, file.buffer.subarray(33)]);
    labels.set(contentOf("," + buffer.toString("base64")), name);
    return { ...file, name: target.name, buffer };
  };
  await scenarioStep("aSameSizeReplacementIsNotShownElsewhere", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    const replacement = sameSizeAs(await picture(page, "a-first", 11), await picture(page, "replacement", 51, 280, 180), "replacement");
    await removeFile(page, "a-first.png");
    await page.locator("#imageInput").setInputFiles(replacement);
    await page.waitForFunction(() => state.images.length === 2 && !appIsBusy(), null, { timeout: 30000 });
    await stepTab(page, "customer");
    const key = await page.evaluate(() => state.images.find((image) => image.name === "a-first.png").session_file_key);
    const other = await run.signedInPage();
    await idle(other);
    // What the server holds under the new file's own key: nothing yet, or its own content, never the old file's.
    const underNewKey = async (id) => {
      const saved = ((await serverQuote(other, id)).draft_files || []).find((file) => file.session_file_key === key);
      return saved ? label(saved.data_url) : "nothing";
    };
    const copied = await underNewKey((await duplicateQuote(other, quote)).id);
    await run.openDashboardQuote(other, quote);
    // The server's file stays listed under its own name and key, as when the names differ; the new file has no content here.
    const out = result.sameSizeReplacement = { size: replacement.buffer.length, copied, opened: await view(other),
      newFile: label(await other.evaluate((key) => state.images.find((image) => image.session_file_key === key)?.data_url || "", key)) };
    await stepTab(other, "images");
    await stepTab(other, "customer");
    out.leaving = await pressBack(other);
    out.underNewKey = await underNewKey(quote);
    await other.context().close();
    check("aSameSizeReplacementIsNotShownElsewhere", same([...out.opened.files].sort(), ["a-first.png=a-first", "a-first.png=none", "a-second.png=a-second"])
      && out.newFile === "none" && out.leaving === "dashboard" && ["nothing", "replacement"].includes(out.underNewKey)
      && out.copied === "nothing", out);
  }));

  // The app's own "Not found" does mean the server has no files: the quote was deleted on another computer, and "Save as
  // a new quote" keeps what this page has. Last, as the deleted quote does not come back for another case.
  await scenarioStep("aDeletedQuoteIsStillCopied", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: ["a-first.png"] });
    const out = result.deletedQuote = { opened: await view(page) };
    const other = await run.signedInPage();
    out.deleted = (await run.api(other, "DELETE", "/api/quote-sessions/" + quote)).body.status;
    await other.context().close();
    await addFile(page, "new-render", 41);
    await openTab(page, "customer").catch(() => {});
    await page.waitForFunction(() => document.querySelector("#excelGeneratingModal")?.classList.contains("is-open"), null, { timeout: 30000 });
    outage.restored();
    await page.locator("#saveAsNewQuoteButton").click();
    await page.waitForFunction((id) => document.querySelector("#excelGeneratingModal")?.classList.contains("is-open") && !appIsBusy()
      && (state.quoteSessionId !== id || document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Quote not saved"), quote, { timeout: 90000 });
    out.dialog = await dialogTitle(page);
    const copy = await page.evaluate(() => state.quoteSessionId);
    out.copy = copy === quote ? "none" : await serverFiles(page, copy);
    check("aDeletedQuoteIsStillCopied", out.deleted === "deleted" && out.dialog === "Saved as a new quote"
      && same(out.copy, ["a-second.png=a-second", "logo=a-logo", "new-render.png=new-render"]), out);
  }));

  stepGroup = "leaving";
  // Holds every quote request of this page until release() is called, then lets the server answer them in the order asked.
  const hangServer = async (page) => {
    let release;
    const up = new Promise((resolve) => { release = resolve; });
    await page.route((url) => url.pathname.startsWith("/api/quote-sessions"), async (route) => { await up; return route.fallback(); });
    return release;
  };
  const slowed = async (page, { read = 0, save = 0 }) => {
    const after = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    await page.route(oneQuote, async (route) => { if (route.request().method() === "GET") await after(read); return route.fallback(); });
    await page.route((url) => url.pathname === "/api/quote-sessions", async (route) => { if (route.request().method() === "POST") await after(save); return route.fallback(); });
  };
  const withNewRender = [...original, "new-render.png=new-render"];
  // Waits until the server holds these files, without touching the page, and returns what it holds.
  const serverFilesOnceSaved = async (page, expected) => {
    for (let tries = 0; tries < 60 && !same(await serverFiles(page), expected); tries += 1) await new Promise((resolve) => setTimeout(resolve, 250));
    return serverFiles(page);
  };

  // PR 568 G2 H2: the server stalls for longer than a save waits, then answers everything in order. The read's answer is
  // there before the save's, which went without its list: the added file must be sent before the quote is left.
  await scenarioStep("aStallBeforeLeavingLosesNoFile", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await addFile(page, "new-render", 41);
    await idle(page);
    outage.restored();
    const release = await hangServer(page);
    const out = result.stall = { sent: listsSentBy(page) };
    setTimeout(release, 10000);
    out.leaving = await pressBack(page);
    out.server = await serverFiles(page);
    await run.openDashboardQuote(page, quote);
    out.reopened = await view(page);
    check("aStallBeforeLeavingLosesNoFile", out.sent[0] === null && out.leaving === "dashboard" && same(out.server, withNewRender)
      && same(out.reopened.files, withNewRender.filter((file) => !file.startsWith("logo"))), out);
  }));

  // The same on a slow line, without a stall: one file removed, one added and the logo replaced.
  await scenarioStep("aSlowAnswerBeforeLeavingLosesNoChange", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await removeFile(page, "a-first.png");
    await addFile(page, "new-render", 41);
    await setLogo(page, "new-logo", 99);
    await stepTab(page, "customer");
    outage.restored();
    await slowed(page, { read: 8400, save: 800 });
    const out = result.slowAnswer = { sent: listsSentBy(page) };
    await page.locator("#projectTitleEditor").fill("Synthetic Project two");
    out.leaving = await pressBack(page, { atOnce: true });
    out.server = await serverFiles(page);
    check("aSlowAnswerBeforeLeavingLosesNoChange", out.sent[0] === null && out.leaving === "dashboard"
      && same(out.server, ["a-second.png=a-second", "new-render.png=new-render", "logo=new-logo"]), out);
  }));

  // The save that would carry the list fails: the quote stays open and says so, and leaving it again sends the list.
  await scenarioStep("aFailedSecondSaveKeepsTheQuoteOpen", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await removeFile(page, "a-second.png");
    await idle(page);
    outage.restored();
    await slowed(page, { read: 8400, save: 800 });
    let refused = 0;
    await page.route((url) => url.pathname === "/api/quote-sessions", (route) => {
      if (route.request().method() !== "POST" || !route.request().postDataJSON().draft_files || refused) return route.fallback();
      refused += 1;
      return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ status: "error", errors: ["Synthetic outage"] }) });
    });
    const out = result.failedSave = { leaving: await pressBack(page), refused, server: await serverFiles(page), open: await view(page) };
    out.leavingAgain = await pressBack(page);
    out.serverAtEnd = await serverFiles(page);
    check("aFailedSecondSaveKeepsTheQuoteOpen", out.leaving === "Quote not saved" && out.refused === 1 && same(out.server, original)
      && same(out.open.files, ["a-first.png=a-first"]) && out.leavingAgain === "dashboard" && same(out.serverAtEnd, ["a-first.png=a-first", "logo=a-logo"]), out);
  }));

  // Staff press a step tab and nothing more, as before they close the tab: the list goes when the late answer is here.
  await scenarioStep("aLateAnswerSendsTheListByItself", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await addFile(page, "new-render", 41);
    await idle(page);
    outage.restored();
    const release = await hangServer(page);
    await openTab(page, "customer");
    setTimeout(release, 9000);
    await new Promise((resolve) => setTimeout(resolve, 9000));
    const out = result.byItself = { server: await serverFilesOnceSaved(page, withNewRender) };
    check("aLateAnswerSendsTheListByItself", same(out.server, withNewRender), out);
  }));

  // The answer comes after staff left that quote and opened another: it changes neither of them.
  await scenarioStep("aLateAnswerLeavesTheNextQuoteAlone", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    let answer;
    const answered = new Promise((resolve) => { answer = resolve; });
    await page.route(oneQuote, async (route) => { if (route.request().method() === "GET") await answered; return route.fallback(); });
    const out = result.nextQuote = { leaving: await pressBack(page) };
    await run.openDashboardQuote(page, otherQuote);
    await removeFile(page, "b-first.png");
    answer();
    await stepTab(page, "customer");
    out.open = await view(page);
    out.leavingNext = await pressBack(page);
    out.servers = [await serverFiles(page), await serverFiles(page, otherQuote)];
    check("aLateAnswerLeavesTheNextQuoteAlone", out.leaving === "dashboard" && out.leavingNext === "dashboard" && same(out.open.files, ["b-second.png=b-second"])
      && same(out.servers[0], original) && same(out.servers[1], ["b-second.png=b-second", "logo=b-logo"]), out);
  }));

  // The late answer's own save is on its way when staff remove a file: its answer does not confirm the list without it.
  await scenarioStep("aFileChangedDuringASaveIsSavedBeforeLeaving", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await addFile(page, "new-render", 41);
    await idle(page);
    outage.restored();
    await slowed(page, { read: 13000, save: 1500 });
    await openTab(page, "customer");
    const listSent = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/api/quote-sessions")
      && Boolean(request.postDataJSON().draft_files), { timeout: 30000 });
    await openTab(page, "images");
    const sent = (await listSent).postDataJSON().draft_files.length;
    await page.locator("#fileList [data-remove-image='0']").click();
    const out = result.duringASave = { sent, savingWhileRemoved: await page.evaluate(() => Boolean(quoteSessionDraftSavePromise) && state.images.length === 2) };
    out.leaving = await pressBack(page);
    out.server = await serverFiles(page);
    check("aFileChangedDuringASaveIsSavedBeforeLeaving", out.sent === 4 && out.savingWhileRemoved && out.leaving === "dashboard"
      && same(out.server, ["a-second.png=a-second", "new-render.png=new-render", "logo=a-logo"]), out);
  }));

  // From now on the page takes this long to read a file staff choose, as from a slow network folder.
  const readSlowly = (page, ms) => page.evaluate((ms) => {
    const read = File.prototype.arrayBuffer;
    File.prototype.arrayBuffer = async function arrayBuffer() { await new Promise((resolve) => setTimeout(resolve, ms)); return read.call(this); };
  }, ms);

  // Waits for the page to ask for a new sign-in. If it does not, says what the page shows instead.
  const askedToSignIn = async (page) => {
    try { await page.waitForURL(/login/, { timeout: 30000 }); } catch {
      throw new Error("No sign-in page: " + JSON.stringify(await page.evaluate(() => ({ view: state.activeAppView, files: state.images.map((image) => image.name),
        loading: elements.dashboardLoadingModal.hidden ? "" : elements.dashboardLoadingTitle.textContent, dialog: document.querySelector("#excelGeneratingModal.is-open #excelGeneratingTitle")?.innerText || "",
        signInEnded: state.authenticationRecoveryRequested, readingFiles: state.browserRecoveryFileOperations }))));
    }
  };

  // Staff choose a file and leave at once, while the page still reads it.
  await scenarioStep("aFileStillBeingReadIsSavedBeforeLeaving", () => inBrowser(async (page) => {
    await run.openDashboardQuote(page, quote);
    await stepTab(page, "images");
    await readSlowly(page, 8000);
    await page.locator("#imageInput").setInputFiles(await picture(page, "new-render", 41));
    const out = result.stillRead = { files: await page.evaluate(() => state.images.length) };
    out.leaving = await pressBack(page, { atOnce: true });
    out.server = await serverFiles(page);
    check("aFileStillBeingReadIsSavedBeforeLeaving", out.files === 2 && out.leaving === "dashboard" && same(out.server, withNewRender), out);
  }));

  // PR 568 G2 L11: the same for a logo still being read.
  await scenarioStep("aLogoStillBeingReadIsSavedBeforeLeaving", () => inBrowser(async (page) => {
    await run.openDashboardQuote(page, quote);
    await stepTab(page, "quote_company");
    await readSlowly(page, 5000);
    await page.locator("#headerLogoInput").setInputFiles(await picture(page, "new-logo", 99, 200, 80));
    const out = result.logoStillRead = { logo: await page.evaluate(() => state.headerLogo?.name || "") };
    out.leaving = await pressBack(page, { atOnce: true });
    out.server = await serverFiles(page);
    check("aLogoStillBeingReadIsSavedBeforeLeaving", out.logo !== "new-logo.png" && out.leaving === "dashboard"
      && same(out.server, [...original.slice(0, 2), "logo=new-logo"]), out);
  }));

  // PR 568 G2 L12: a file that cannot be read, or whose read never ends (the page's minute is shortened here), keeps the
  // quote open with its message. The quote is then left as it was, and pressing Back again leaves.
  const unread = {
    aFileThatCannotBeReadSaysSoAfterBack: ["images", "#imageInput", async () => { await new Promise((resolve) => setTimeout(resolve, 1500)); throw new Error("Synthetic read failure"); }],
    aFileWhoseReadNeverEndsDoesNotHoldThePage: ["images", "#imageInput", () => new Promise(() => {})],
    aLogoWhoseReadNeverEndsDoesNotHoldThePage: ["quote_company", "#headerLogoInput", () => new Promise(() => {})],
  };
  for (const [name, [panel, input, read]] of Object.entries(unread)) {
    await scenarioStep(name, () => inBrowser(async (page) => {
      await run.openDashboardQuote(page, quote);
      await stepTab(page, panel);
      await page.evaluate((source) => {
        const later = window.setTimeout;
        window.setTimeout = (body, ms, ...rest) => later(body, ms === 60000 ? 2000 : ms, ...rest);
        File.prototype.arrayBuffer = new Function(`return (${source})()`);
      }, read.toString());
      await page.locator(input).setInputFiles(await picture(page, "unread-file", 41));
      await page.locator("#backToDashboardButton").click();
      const waiting = await page.evaluate(() => state.quoteSessionDashboardBusy);
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 20000 });
      const out = result[name] = { waiting, view: await page.evaluate(() => state.activeAppView),
        popup: await page.evaluate(() => (document.querySelector("#stepMessagePopup").hidden ? "" : document.querySelector("#stepMessagePopup").innerText)) };
      out.leaving = await pressBack(page);
      out.server = await serverFiles(page);
      check(name, out.waiting && out.view === "quote" && out.popup.includes("could not be securely verified") && out.leaving === "dashboard"
        && same(out.server, original), out);
    }));
  }

  // PR 568 G2 H3: the sign-in has ended, and the answer to the new logo's save says so only while Back to Dashboard waits
  // for a file still being read. The page keeps its work in this tab and asks for a new sign-in; then all of it is saved.
  for (const [name, opened] of [["aSignInEndedWhileAFileIsReadLosesNothing", true], ["aSignInEndedWhileAFileIsReadKeepsANewQuote", false]]) {
    await scenarioStep(name, () => inBrowser(async (page) => {
      let own = { id: quote, files: original.slice(0, 2) };
      if (opened) await run.openDashboardQuote(page, quote);
      else {
        await run.buildToBasis(page, { knownDetails: "Synthetic quote" });
        await run.tickOpenLines(page);
        await run.confirm(page, { goOn: false });
        await run.finishDetails(page, { toOutput: false });
        await idle(page);
        own = await page.evaluate(() => ({ id: state.quoteSessionId, files: state.images.map((image) => `${image.name}=unknown`) }));
      }
      await stepTab(page, "quote_company");
      let leaves;
      const left = new Promise((resolve) => { leaves = resolve; });
      // The server's own answer to a page without a sign-in. Its answer to the save itself can come before it has read the
      // files, and the browser then sees a lost connection instead.
      let refusal = null;
      await page.route((url) => url.pathname === "/api/quote-sessions", async (route) => {
        if (route.request().method() !== "POST" || !refusal) return route.fallback();
        await left;
        return route.fulfill(refusal);
      });
      const out = result[name] = { deletes: 0 };
      page.on("request", (request) => { if (request.method() === "DELETE") out.deletes += 1; });
      await page.context().clearCookies();
      const refused = await page.request.get(run.server.baseUrl + "/api/quote-sessions");
      refusal = { status: refused.status(), contentType: "application/json", body: await refused.text() };
      const saving = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/api/quote-sessions"), { timeout: 30000 });
      await page.locator("#headerLogoInput").setInputFiles(await picture(page, "new-logo", 99, 200, 80));
      await saving;
      await readSlowly(page, 3000);
      await openTab(page, "images");
      await page.locator("#imageInput").setInputFiles(await picture(page, "new-render", 41));
      await page.locator("#backToDashboardButton").click();
      out.waiting = await page.evaluate(() => state.images.length === 0 || !state.images.some((image) => image.name === "new-render.png"));
      leaves();
      await askedToSignIn(page);
      out.refusal = refusal.status;
      refusal = null;
      await signIn(page, run.server.baseUrl);
      await idle(page);
      out.leaving = await page.evaluate(() => state.activeAppView) === "dashboard" ? "dashboard" : await pressBack(page);
      out.server = await serverFiles(page, own.id);
      check(name, out.refusal === 401 && out.waiting && out.deletes === 0 && out.leaving === "dashboard" && same(out.server, [...own.files, "new-render.png=new-render", "logo=new-logo"]), out);
    }));
  }

  // PR 568 G2 L9: another tab keeps the browser's own file store busy. A file already read goes to the server without it.
  await scenarioStep("leavingDoesNotWaitForTheBrowsersFileStore", () => inBrowser(async (page) => {
    await run.openDashboardQuote(page, quote);
    await stepTab(page, "images");
    const tab = await page.context().newPage();
    await tab.goto(run.server.baseUrl + "/");
    await idle(tab);
    await tab.evaluate(async () => {
      const db = await openSessionFileDb();
      const store = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readwrite").objectStore(QUOTE_SESSION_FILE_STORE_NAME);
      const hold = () => { store.getKey("none").onsuccess = () => { if (!window.storeReleased) hold(); }; };
      hold();
    });
    await page.bringToFront();
    await page.locator("#imageInput").setInputFiles(await picture(page, "new-render", 41));
    await page.waitForFunction(() => state.images.length === 3, null, { timeout: 20000 });
    const out = result.storeHeld = { stored: await page.evaluate(() => [...persistedSessionFiles.records.values()].some((file) => file.name === "new-render.png")) };
    try { out.leaving = await pressBack(page, { atOnce: true }); } finally { await tab.evaluate(() => { window.storeReleased = true; }); }
    out.server = await serverFiles(page);
    check("leavingDoesNotWaitForTheBrowsersFileStore", !out.stored && out.leaving === "dashboard" && same(out.server, withNewRender), out);
  }));

  // Another computer saved the quote, so this page's save is refused while it still reads a file: "Save as a new quote".
  const refusedWhileReading = async (page, readMs) => {
    await run.openDashboardQuote(page, quote);
    const other = await run.signedInPage();
    await idle(other);
    await run.openDashboardQuote(other, quote);
    await addFile(other, "other-render", 61);
    await stepTab(other, "customer");
    await other.context().close();
    await removeFile(page, "a-second.png");
    await readSlowly(page, readMs);
    await page.locator("#imageInput").setInputFiles(await picture(page, "new-render", 41));
    await openTab(page, "customer").catch(() => {});
    await page.waitForFunction(() => document.querySelector("#saveAsNewQuoteButton")?.offsetParent, null, { timeout: 30000 });
    return page.evaluate(() => state.images.length === 1 && state.browserRecoveryFileOperations === 1);
  };
  const copiedQuote = async (page) => {
    await page.waitForFunction(() => document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Saved as a new quote" && !appIsBusy(), null, { timeout: 60000 });
    return serverFiles(page, await page.evaluate(() => state.quoteSessionId));
  };

  // PR 568 G2 L10: the copy waits for the file, else it would lack it without a word.
  await scenarioStep("aNewQuoteHoldsAFileStillBeingRead", () => inBrowser(async (page) => {
    const out = result.copyWhileRead = { reading: await refusedWhileReading(page, 6000) };
    await page.locator("#saveAsNewQuoteButton").click();
    out.copy = await copiedQuote(page);
    out.source = await serverFiles(page);
    check("aNewQuoteHoldsAFileStillBeingRead", out.reading && same(out.copy, ["a-first.png=a-first", "new-render.png=new-render", "logo=a-logo"])
      && same(out.source, [...original, "other-render.png=other-render"]), out);
  }));

  // The sign-in ends while the copy waits for the file. The page keeps its work in this tab and asks for a new sign-in,
  // instead of staying on the loading screen; after it the work is still there and can be saved as a new quote.
  await scenarioStep("aSignInEndedWhileACopyWaitsKeepsTheWork", () => inBrowser(async (page) => {
    const out = result.copySignIn = { reading: await refusedWhileReading(page, 6000) };
    await page.locator("#saveAsNewQuoteButton").click();
    await page.context().clearCookies();
    await page.evaluate(() => { void loadQuoteDashboard({ showLoading: false }); });
    await askedToSignIn(page);
    await signIn(page, run.server.baseUrl);
    await page.waitForFunction(() => document.querySelector("#saveAsNewQuoteButton")?.offsetParent && !appIsBusy(), null, { timeout: 60000 });
    out.open = await view(page);
    await page.locator("#saveAsNewQuoteButton").click();
    out.copy = await copiedQuote(page);
    check("aSignInEndedWhileACopyWaitsKeepsTheWork", out.reading && same(out.open.files, ["a-first.png=a-first", "new-render.png=new-render"])
      && same(out.copy, ["a-first.png=a-first", "new-render.png=new-render", "logo=a-logo"]), out);
  }));

  // The sign-in has ended and an unsent chat question in its open box keeps the page from going to the sign-in page. The
  // loading screen closes, so staff can clear the question and go on: all of their work reaches the new quote after the new
  // sign-in.
  await scenarioStep("aCopyRefusedByAnEndedSignInGivesThePageBack", () => inBrowser(async (page) => {
    const savedQuotes = async () => (await (await page.request.get(run.server.baseUrl + "/api/quote-sessions")).json()).quote_sessions.map((saved) => saved.session_id);
    const before = await savedQuotes();
    const out = result.copyRefused = { reading: await refusedWhileReading(page, 2000) };
    await page.waitForFunction(() => state.images.length === 2);
    await page.evaluate(() => { document.querySelector("#basisReviewSurface [data-revise-section]").click(); elements.basisChatPrompt.value = "Synthetic question"; });
    await page.context().clearCookies();
    await page.locator("#saveAsNewQuoteButton").click();
    await page.waitForFunction(() => state.authenticationRecoveryRequested && !appIsBusy(), null, { timeout: 30000 });
    await page.evaluate(() => { elements.basisChatPrompt.value = ""; });
    await page.locator("#backToDashboardButton").click();
    await askedToSignIn(page);
    await signIn(page, run.server.baseUrl);
    await idle(page);
    out.leaving = await page.evaluate(() => state.activeAppView) === "dashboard" ? "dashboard" : await pressBack(page);
    out.copies = await Promise.all((await savedQuotes()).filter((id) => !before.includes(id)).map((id) => serverFiles(page, id)));
    check("aCopyRefusedByAnEndedSignInGivesThePageBack", out.leaving === "dashboard" && out.copies.length === 1
      && same(out.copies[0], ["a-first.png=a-first", "new-render.png=new-render", "logo=a-logo"]), out);
  }));

  // Confirm saves the quote's words and prices without its files. It does not make a file still owed count as saved, also
  // after a refresh: the quote is not left before the file is sent. Its own quote, analysed with the file it has.
  await scenarioStep("confirmDoesNotCountAnOwedFileAsSaved", () => inBrowser(async (page) => {
    await run.buildToBasis(page, { knownDetails: "Synthetic quote" });
    await run.tickOpenLines(page);
    await run.confirm(page);
    await idle(page);
    const own = await page.evaluate(() => ({ id: state.quoteSessionId, file: state.images[0].name }));
    await toDashboard(page);
    const outage = await refreshWithoutFiles(page, { lost: [own.file], id: own.id });
    const out = result.confirmed = { opened: await view(page) };
    await setLogo(page, "new-logo", 99);
    await stepTab(page, "basis");
    for (const tag of ["Exclude", "Include"]) { await run.tag(page, line.id, tag); await idle(page); }
    await run.confirm(page);
    await page.waitForFunction(() => state.basisConfirmed && state.activeSidePanel === "output", null, { timeout: 60000 });
    await idle(page);
    out.midway = await serverFiles(page, own.id);
    await page.reload();
    await idle(page);
    out.leaving = await pressBack(page);
    outage.restored();
    out.leavingAgain = await pressBack(page);
    out.server = await serverFiles(page, own.id);
    check("confirmDoesNotCountAnOwedFileAsSaved", out.opened.files[0] === `${own.file}=none` && !out.midway.includes("logo=new-logo")
      && out.leaving === "Quote not saved" && out.leavingAgain === "dashboard"
      && out.server.length === 2 && out.server.includes("logo=new-logo") && !out.server.includes(`${own.file}=none`), out);
  }));

  // PR 568 G2 L7: an answer without a file list does not say the quote has no files. withoutList(): the page's reads of
  // the quote get such answers until it returns.
  const withoutFileLists = async (page) => {
    let without = true;
    await page.route(oneQuote, async (route) => {
      if (route.request().method() !== "GET" || !without) return route.fallback();
      const response = await route.fetch();
      const body = await response.json();
      delete body.quote_session.draft_files;
      return route.fulfill({ response, json: body });
    });
    return () => { without = false; };
  };

  // Opened with it: the files stay on the server through a save of words, and a file added then is saved beside them.
  await scenarioStep("aQuoteOpenedWithoutItsFileListKeepsTheFiles", () => inBrowser(async (page) => {
    const listsAreBack = await withoutFileLists(page);
    await run.openDashboardQuote(page, quote);
    const out = result.noList = { opened: await view(page) };
    await saveTitle(page, "Synthetic Project two");
    const saved = await serverQuote(page);
    out.midway = [saved.customer_summary.project_name, await serverFiles(page)];
    listsAreBack();
    await addFile(page, "new-render", 41);
    out.leaving = await pressBack(page);
    out.server = await serverFiles(page);
    check("aQuoteOpenedWithoutItsFileListKeepsTheFiles", same(out.opened.files, withoutContent) && out.midway[0] === "Synthetic Project two"
      && same(out.midway[1], original) && out.leaving === "dashboard" && same(out.server, withNewRender), out);
  }));

  // Duplicated with it: no copy is made that lacks the files.
  await scenarioStep("noCopyIsMadeWithoutTheFiles", () => inBrowser(async (page) => {
    await withoutFileLists(page);
    const quotes = async () => (await (await page.request.get(run.server.baseUrl + "/api/quote-sessions")).json()).quote_sessions.length;
    const out = result.noCopy = { before: await quotes() };
    await page.locator(`#dashboardSessionsList [data-quote-session-id="${quote}"]`).click();
    await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
    await idle(page);
    out.after = await quotes();
    out.said = await page.evaluate(() => state.quoteSessionRestoreError);
    check("noCopyIsMadeWithoutTheFiles", out.after === out.before && out.said === "The duplicated quote could not be saved. Code: INTERNAL_ERROR.", out);
  }));

  // "Save as a new quote" needs the server's whole answer: each other one refuses the copy and keeps the page's work.
  await scenarioStep("noNewQuoteIsSavedWithoutTheFiles", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: ["a-first.png"] });
    const other = await run.signedInPage();
    await idle(other);
    await run.openDashboardQuote(other, quote);
    await addFile(other, "other-render", 61);
    await stepTab(other, "customer");
    await other.context().close();
    const conflict = () => page.waitForFunction(() => !appIsBusy() && document.querySelector("#excelGeneratingModal")?.classList.contains("is-open")
      && ["Quote not saved", "Saved as a new quote"].includes(document.querySelector("#excelGeneratingTitle")?.innerText.trim()), null, { timeout: 90000 });
    await addFile(page, "new-render", 41);
    await openTab(page, "customer").catch(() => {});
    await conflict();
    outage.restored();
    const saved = await serverQuote(page);
    const whole = JSON.stringify({ status: "ok", quote_session: saved });
    const json = (body) => ({ status: 200, contentType: "application/json", body });
    const answers = {
      cutShort: json(whole.slice(0, 5000)),
      withoutContent: json(JSON.stringify({ quote_session: { ...saved, draft_files: saved.draft_files.map((file) => ({ ...file, data_url: "" })) } })),
      noList: json(JSON.stringify({ quote_session: { ...saved, draft_files: undefined } })),
      proxys404: { status: 404, contentType: "text/plain", body: "404 page not found" },
    };
    const queue = [];
    await page.route(oneQuote, (route) => (route.request().method() === "GET" && queue.length ? route.fulfill(queue.shift()) : route.fallback()));
    const out = result.newQuote = { refused: {} };
    for (const [name, answer] of Object.entries(answers)) {
      queue.push(answer);
      await page.locator("#saveAsNewQuoteButton").click();
      await page.waitForFunction(() => appIsBusy(), null, { timeout: 5000 }).catch(() => {});
      await conflict();
      out.refused[name] = [await dialogTitle(page), await page.evaluate((id) => state.quoteSessionId === id, quote), queue.length];
      if (out.refused[name][0] !== "Quote not saved") break;
    }
    if (Object.values(out.refused).every(([title]) => title === "Quote not saved")) {
      await page.locator("#saveAsNewQuoteButton").click();
      await page.waitForFunction(() => document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Saved as a new quote" && !appIsBusy(), null, { timeout: 90000 });
      out.copy = await serverFiles(page, await page.evaluate(() => state.quoteSessionId));
      out.source = await serverFiles(page);
    }
    check("noNewQuoteIsSavedWithoutTheFiles", Object.values(out.refused).every((seen) => JSON.stringify(seen) === '["Quote not saved",true,0]')
      && same(out.copy || [], withNewRender) && same(out.source || [], [...original, "other-render.png=other-render"]), out);
  }));

  // #209 row 24: the read of the quote's files never answers. "Save as a new quote" waits for it one read limit at most
  // (a minute; a second here), and works as soon as the server is well, though the stalled read still runs. Pricing
  // references that never answer are waited for 8 seconds.
  await scenarioStep("aStalledReadDoesNotHoldANewQuote", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: ["a-first.png"], reads: 1 });
    await page.evaluate(() => { draftFileContents.readLimitMs = 1000; draftFileContents.saveWaitMs = 100; });
    const neverAnswered = (route) => (route.request().method() === "GET" ? undefined : route.fallback());
    await page.route(oneQuote, neverAnswered);
    // Three reads run to their limits, each twice as long as the one before, as saves ask for the files.
    for (const title of ["Synthetic slow one", "Synthetic slow two", "Synthetic slow three"]) {
      await saveTitle(page, title);
      await page.waitForFunction(() => !draftFileContents.reading, null, { timeout: 15000 });
    }
    // Someone else saves the quote, so this page cannot.
    const other = await run.signedInPage();
    await idle(other);
    await run.openDashboardQuote(other, quote);
    await addFile(other, "other-render", 61);
    await stepTab(other, "customer");
    await other.context().close();
    const asked = async (pressed) => {
      await page.waitForFunction(() => !appIsBusy() && !elements.excelGeneratingModal.hidden, null, { timeout: 40000 });
      return { seconds: Math.round((Date.now() - pressed) / 100) / 10, said: await page.evaluate(() => elements.excelGeneratingTitle.textContent.trim() + ": " + elements.excelGeneratingMessage.textContent.trim()),
        choices: await page.locator("#saveAsNewQuoteButton").isVisible() };
    };
    await page.locator("#projectTitleEditor").fill("Synthetic work to keep");
    await asked(Date.now());
    const saveAsNew = async () => {
      const pressed = Date.now();
      await page.locator("#saveAsNewQuoteButton").click();
      return asked(pressed);
    };
    const out = result.stalledRead = { unanswered: await saveAsNew() };
    await page.unroute(oneQuote, neverAnswered);
    await page.route("**/api/profiles", () => undefined);
    out.references = await saveAsNew();
    await page.unroute("**/api/profiles");
    out.well = await saveAsNew();
    out.copy = await serverFiles(page, await page.evaluate(() => state.quoteSessionId));
    check("aStalledReadDoesNotHoldANewQuote", out.unanswered.seconds < 4 && out.unanswered.choices
      && out.unanswered.said.startsWith("Quote not saved: Your work could not be saved as a new quote. Please try again.")
      && out.references.seconds < 15 && out.references.choices && out.references.said.includes("the pricing references could not be read.")
      && out.well.said.startsWith("Saved as a new quote: ") && same(out.copy, original), out);
  }));

  stepGroup = "words";
  // The message about files says that everything else is saved, so it is never on screen while another change is not.
  // Every message staff see, in turn; "" when it closes.
  const watchWords = (page) => page.evaluate(() => {
    window.wordsSeen = [];
    const note = () => {
      const now = elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.textContent.trim() + ": " + elements.excelGeneratingMessage.textContent.trim();
      if (now !== (window.wordsSeen.at(-1) || "")) window.wordsSeen.push(now);
    };
    new MutationObserver(note).observe(elements.excelGeneratingModal, { attributes: true, subtree: true, childList: true, characterData: true });
  });
  const wordsSeen = async (page) => (await page.evaluate(() => window.wordsSeen.filter(Boolean)))
    .map((words) => (words.startsWith(FILES_MAY_NOT_BE_SAVED) ? "files" : words.startsWith("Quote not saved: Quote could not be saved.") ? "refused" : words));
  // The server's refusal of a save over a limit, with its own words.
  const OVER_A_LIMIT = { status: 413, contentType: "application/json", body: JSON.stringify({ status: "blocked", limit_message: "Synthetic limit reached.", error_code: "UPLOAD_LIMIT_EXCEEDED" }) };
  const LIMIT_WORDS = "Quote could not be saved. Synthetic limit reached.";
  // This page's saves never leave it, as when the connection goes while the page is left.
  const cutOffSaves = (page) => page.evaluate(() => {
    const real = window.fetch;
    window.fetch = (url, options) => (options?.method === "POST" && String(url).includes("/api/quote-sessions") ? Promise.reject(new TypeError("Synthetic: cut off")) : real(url, options));
  });
  // How the server takes this page's whole-quote saves: "accept", "refuse", "limit", or a promise to wait for and then refuse.
  const saves = async (page) => {
    const taken = { answer: "accept", count: 0, letGo: null };
    const released = new Promise((resolve) => { taken.letGo = resolve; });
    await page.route("**/api/quote-sessions", async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      const { answer } = taken;
      taken.count += 1;
      if (answer === "hold") await released;
      if (answer === "accept" || answer === "hold") return route.fallback();
      if (answer === "limit") return route.fulfill(OVER_A_LIMIT);
      if (answer !== "refuse") await answer;
      return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Synthetic server error."] }) }).catch(() => {});
    });
    return taken;
  };
  const boxNow = (page) => page.evaluate(() => elements.excelGeneratingMessage.textContent.trim());
  const closeBox = async (page) => { await page.keyboard.press("Escape"); await page.waitForTimeout(400); };
  const signatoryIsSaved = async (page, name) => JSON.stringify((await serverQuote(page)).draft_state).includes(name);

  // A new logo is held back, and staff open the box for a profile's name before the message comes. The name they typed
  // just before is then refused: while that box is open, or on its way as they close it. They read that refusal only.
  // The files message comes once the rest is saved, and once.
  for (const [name, late] of [["aRefusedSaveIsNotCalledSaved", false], ["aSaveOnItsWayIsNotCalledSaved", true]]) {
    await scenarioStep(name, () => inBrowser(async (page) => {
      await refreshWithoutFiles(page, { lost: allLost });
      const out = result[name] = {};
      await stepTab(page, "quote_company");
      await watchWords(page);
      const server = await saves(page);
      let refuse = null;
      let accept = null;
      // The logo's own save is still on its way as staff go on.
      await page.route("**/api/quote-sessions", async (route) => {
        if (route.request().method() === "POST" && !accept) await new Promise((resolve) => { accept = resolve; });
        await route.fallback();
      });
      await page.locator("#headerLogoInput").setInputFiles(await picture(page, "new-logo", 99, 200, 80));
      while (!accept) await page.waitForTimeout(50);
      await page.locator("#companySignatoryEditor").fill("Synthetic Signatory two");
      await page.locator("#savePresetButton").click();
      await page.locator("#profileNameInput").waitFor({ state: "visible", timeout: 5000 });
      accept();
      while (server.count < 1) await page.waitForTimeout(20);
      server.answer = late ? new Promise((resolve) => { refuse = resolve; }) : "refuse";
      while (server.count < 2) await page.waitForTimeout(50);
      if (!late) await idle(page);
      await closeBox(page);
      out.asTheBoxCloses = await wordsSeen(page);
      refuse?.();
      await idle(page);
      await page.waitForTimeout(400);
      await closeBox(page);
      out.refused = await wordsSeen(page);
      out.savedMeanwhile = await signatoryIsSaved(page, "Synthetic Signatory two");
      server.answer = "accept";
      await page.locator("#companySignatoryEditor").fill("Synthetic Signatory three");
      await idle(page);
      await page.waitForTimeout(400);
      out.afterTheRest = await wordsSeen(page);
      out.saved = await signatoryIsSaved(page, "Synthetic Signatory three");
      await closeBox(page);
      await page.locator("#companySignatoryEditor").fill("Synthetic Signatory four");
      await idle(page);
      out.atTheEnd = await wordsSeen(page);
      out.server = await serverFiles(page);
      check(name, same(out.asTheBoxCloses, late ? [] : ["refused"]) && same(out.refused, ["refused"]) && !out.savedMeanwhile
        && JSON.stringify(out.afterTheRest) === JSON.stringify(["refused", "files"]) && out.saved && out.atTheEnd.length === 2 && same(out.server, original), out);
    }));
  }

  // A save refused for a reason of its own: Back to Dashboard gives that reason, never the words about files, which come
  // once the server takes the change.
  await scenarioStep("aStatedReasonIsKeptBesideHeldBackFiles", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    const out = result.statedReason = {};
    await stepTab(page, "customer");
    await watchWords(page);
    const server = await saves(page);
    server.answer = "limit";
    await page.locator("#projectTitleEditor").fill("Synthetic words over a limit");
    await idle(page);
    await addFile(page, "new-render", 41);
    await idle(page);
    out.beforeBack = await wordsSeen(page);
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => !appIsBusy() && !elements.excelGeneratingModal.hidden, null, { timeout: 40000 });
    out.back = await wordsSeen(page);
    out.reason = await boxNow(page);
    await closeBox(page);
    out.closed = await wordsSeen(page);
    server.answer = "accept";
    await stepTab(page, "customer");
    await page.locator("#projectTitleEditor").fill("Synthetic words within it");
    await idle(page);
    await page.waitForTimeout(400);
    out.afterTheRest = await wordsSeen(page);
    out.title = (await serverQuote(page)).customer_summary.project_name;
    check("aStatedReasonIsKeptBesideHeldBackFiles", !out.beforeBack.length && out.back.join() === "refused" && out.reason.startsWith(LIMIT_WORDS)
      && out.closed.join() === "refused" && out.afterTheRest.join() === "refused,files" && out.title === "Synthetic words within it", out);
  }));

  // Back to Dashboard found the files not saved, but another box was open. Words typed after that are refused: the files
  // message Back left waits until they are saved too.
  await scenarioStep("whatBackSaysWaitsForARefusedSave", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost });
    const out = result.whatBackSays = {};
    await addFile(page, "new-render", 41);
    await stepTab(page, "customer");
    await closeFilesNotice(page);
    await watchWords(page);
    const server = await saves(page);
    await page.evaluate(() => { elements.backToDashboardButton.click(); state.profileNameMode = "save"; renderProfileNameModal(); });
    await page.waitForFunction(() => elements.dashboardLoadingModal.hidden && !appIsBusy(), null, { timeout: 40000 });
    server.answer = "refuse";
    await page.locator("#projectTitleEditor").fill("Synthetic words refused");
    await idle(page);
    for (let close = 0; close < 3; close += 1) await closeBox(page);
    out.refused = await wordsSeen(page);
    server.answer = "accept";
    await page.locator("#projectTitleEditor").fill("Synthetic words saved");
    await idle(page);
    await page.waitForTimeout(400);
    out.afterTheRest = await wordsSeen(page);
    out.title = (await serverQuote(page)).customer_summary.project_name;
    check("whatBackSaysWaitsForARefusedSave", same(out.refused, ["refused"]) && JSON.stringify(out.afterTheRest) === JSON.stringify(["refused", "files"])
      && out.title === "Synthetic words saved", out);
  }));

  // A new logo waits for the server's files, and staff then only tick lines, which are saved on their own. They are told
  // as after any other save, when the read of the files ends without an answer, and once. The limits are shortened here.
  await scenarioStep("aHeldBackLogoIsSaidWhenStaffOnlyTick", () => inBrowser(async (page) => {
    await refreshWithoutFiles(page, { lost: allLost, reads: 1 });
    await page.evaluate(() => { Object.assign(draftFileContents, { readLimitMs: 9000, saveWaitMs: 300 }); });
    await page.route(oneQuote, (route) => (route.request().method() === "GET" ? undefined : route.fallback()));
    const out = result.onlyTicks = { sent: [] };
    await setLogo(page, "new-logo", 99);
    await watchWords(page);
    page.on("request", (request) => { if (request.method() === "POST" && request.url().includes("/api/quote-sessions")) out.sent.push(new URL(request.url()).pathname.split("/").at(-1)); });
    await openTab(page, "basis");
    await run.tag(page, line.id, "Exclude");
    await idle(page);
    out.reading = await page.evaluate(() => Boolean(draftFileContents.reading));
    out.tickSaved = [...out.sent];
    await page.waitForFunction(() => !draftFileContents.reading, null, { timeout: 30000 });
    await page.waitForTimeout(400);
    out.atTheReadsEnd = await wordsSeen(page);
    await closeFilesNotice(page);
    for (const tag of ["Include", "Exclude"]) { await run.tag(page, line.id, tag); await idle(page); }
    out.atTheEnd = await wordsSeen(page);
    out.server = await serverFiles(page);
    check("aHeldBackLogoIsSaidWhenStaffOnlyTick", out.reading && out.tickSaved.at(-1) === "line-decisions" && same(out.atTheReadsEnd, ["files"])
      && same(out.atTheEnd, ["files"]) && same(out.server, original), out);
  }));

  // A quote of the case's own, finished with the file it has and confirmed again after a tick, whose files are then not read. The
  // limits are shortened here.
  const ownQuoteReadyToConfirm = async (page) => {
    await run.buildToBasis(page, { knownDetails: "Synthetic quote" });
    await run.tickOpenLines(page);
    await run.confirm(page);
    await idle(page);
    const own = await page.evaluate(() => ({ id: state.quoteSessionId, file: state.images[0].name }));
    await toDashboard(page);
    await refreshWithoutFiles(page, { lost: [own.file], reads: 1, id: own.id });
    await page.route("**/api/quote-sessions/" + own.id, (route) => (route.request().method() === "GET" ? undefined : route.fallback()));
    await page.evaluate(() => { Object.assign(draftFileContents, { readLimitMs: 12000, saveWaitMs: 300 }); });
    return own;
  };

  // Staff confirm the quote while the read of the files runs: they are told at its end, as after any other save. An amount
  // typed in Output and not entered yet is not saved either: the message waits until staff enter it or press Escape.
  // A new logo that waits for the server's files, and an amount typed in Output while their read ends.
  const typedAsTheReadEnds = async (page, out) => {
    await ownQuoteReadyToConfirm(page);
    await setLogo(page, "new-logo", 99);
    await openTab(page, "basis");
    for (const tag of ["Exclude", "Include"]) { await run.tag(page, line.id, tag); await idle(page); }
    await run.confirm(page);
    await page.waitForFunction(() => state.basisConfirmed && state.activeSidePanel === "output", null, { timeout: 60000 });
    await idle(page);
    await watchWords(page);
    await page.locator('#pricingMatchesBody [data-output-edit-field="quantity"]').first().click();
    await page.locator("[data-output-editor-field]").first().fill("7");
    out.reading = await page.evaluate(() => Boolean(draftFileContents.reading));
    await page.waitForFunction(() => !draftFileContents.reading, null, { timeout: 30000 });
    await page.waitForTimeout(400);
    out.whileTyping = await wordsSeen(page);
  };
  await scenarioStep("anAmountStillTypedIsNotCalledSaved", () => inBrowser(async (page) => {
    const out = result.stillTyped = {};
    await typedAsTheReadEnds(page, out);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(400);
    out.afterEscape = await wordsSeen(page);
    // The Escape that closed the amount does not close the message as well (#209 row 70).
    out.onScreen = await saidNow(page);
    check("anAmountStillTypedIsNotCalledSaved", out.reading && same(out.whileTyping, []) && same(out.afterEscape, ["files"])
      && out.onScreen.startsWith(FILES_MAY_NOT_BE_SAVED), out);
  }));

  // The amount is entered and the server refuses it: at no moment do staff read that their other changes are saved, in
  // Output or as a quantity on Quote Basis (#209 row 72).
  await scenarioStep("anAmountJustEnteredIsNotCalledSaved", () => inBrowser(async (page) => {
    const out = result.justEntered = {};
    await typedAsTheReadEnds(page, out);
    const taken = await saves(page);
    taken.answer = "refuse";
    await page.keyboard.press("Enter");
    await idle(page);
    await page.waitForTimeout(600);
    out.refused = await wordsSeen(page);
    await closeBox(page);
    taken.answer = "hold";
    await openTab(page, "basis");
    await (await run.basisControl(page, line.id, "[data-basis-quantity-edit]")).click();
    const size = page.locator("#basisReviewSurface .basis-quantity-input").first();
    await size.fill("44");
    // The save of the amount goes through while the quantity is still open.
    await page.evaluate(() => keepQuoteChange());
    taken.answer = "accept";
    taken.letGo();
    await page.waitForFunction(() => !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    await page.waitForTimeout(400);
    out.whileOpen = await wordsSeen(page);
    taken.answer = "refuse";
    await size.press("Enter");
    await idle(page);
    await page.waitForTimeout(600);
    out.sizeRefused = await wordsSeen(page);
    check("anAmountJustEnteredIsNotCalledSaved", out.reading && same(out.whileTyping, []) && same(out.refused, ["refused"])
      && same(out.whileOpen, ["refused"]) && same(out.sizeRefused, ["refused", "refused"]), out);
  }));

  // A box opened and entered, or left, without a change saves nothing, so the message about files comes right then: in
  // Output with Enter and by leaving the box, and as a quantity on Quote Basis (#209 row 70).
  await scenarioStep("aBoxClosedWithoutAChangeStillSaysTheFiles", () => inBrowser(async (page) => {
    const out = result.withoutAChange = {};
    await typedAsTheReadEnds(page, out);
    const box = page.locator("[data-output-editor-field]").first();
    const seenNow = async () => { await page.waitForTimeout(400); const seen = await wordsSeen(page); await closeBox(page); await page.evaluate(() => { window.wordsSeen = []; }); return seen; };
    await box.fill(await box.evaluate((input) => input.defaultValue));
    await box.press("Enter");
    out.enter = await seenNow();
    // The read of the files ends without an answer once more, with a box open.
    const readEndsAgain = async () => {
      await page.waitForFunction(() => !draftFileContents.reading, null, { timeout: 30000 });
      out.heldBack = await page.evaluate(() => { refusedQuoteSave.files.said = ""; refusedQuoteSave.noteFiles(); return draftFileContents.changeIsHeldBack(); });
      await page.waitForTimeout(400);
      return wordsSeen(page);
    };
    await page.locator('#pricingMatchesBody [data-output-edit-field="quantity"]').first().click();
    out.whileOpen = await readEndsAgain();
    await box.evaluate((input) => input.blur());
    out.leaving = await seenNow();
    await openTab(page, "basis");
    await (await run.basisControl(page, line.id, "[data-basis-quantity-edit]")).click();
    out.whileSizeOpen = await readEndsAgain();
    await page.locator("#basisReviewSurface .basis-quantity-input").first().press("Enter");
    out.size = await seenNow();
    check("aBoxClosedWithoutAChangeStillSaysTheFiles", out.reading && [out.whileTyping, out.whileOpen, out.whileSizeOpen].every((seen) => same(seen, []))
      && [out.enter, out.leaving, out.size].every((seen) => same(seen, ["files"])), out);
  }));

  // The files are read after all while the message waits, and nothing is held back any more: it is not said (#209 row 71).
  await scenarioStep("filesReadMeanwhileAreNotCalledUnread", () => inBrowser(async (page) => {
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    const out = result.readMeanwhile = {};
    await stepTab(page, "customer");
    // Refreshed with these words unsent, so this page cannot tell whether a file was changed too.
    await cutOffSaves(page);
    await page.locator("#projectTitleEditor").fill("Synthetic words before a refresh");
    let release = null;
    await page.route("**/api/quote-sessions", async (route) => {
      if (route.request().method() === "POST" && !release) await new Promise((resolve) => { release = resolve; });
      return route.fallback();
    });
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && Boolean(quoteSessionDraftSavePromise), null, { timeout: 30000 });
    await watchWords(page);
    for (let wait = 0; wait < 200 && !release; wait += 1) await page.waitForTimeout(50);
    out.held = Boolean(release);
    out.owed = await page.evaluate(() => draftFileContents.listIsOwed());
    // Typed and undone while the save of those words is on its way; the server is well again.
    if (await page.evaluate(() => state.activeSidePanel) !== "customer") await openTab(page, "customer");
    await page.locator("#projectTitleEditor").fill("Synthetic words before a refresh x");
    await page.locator("#projectTitleEditor").fill("Synthetic words before a refresh");
    await page.waitForTimeout(100);
    outage.restored();
    release?.();
    await idle(page);
    await page.waitForTimeout(1500);
    out.words = await wordsSeen(page);
    out.owedAtTheEnd = await page.evaluate(() => draftFileContents.listIsOwed());
    check("filesReadMeanwhileAreNotCalledUnread", out.owed && out.held && same(out.words, []) && !out.owedAtTheEnd, out);
  }));

  // Confirm sends the quote with its prices, and the read of the files ends while it is on its way. Refused for a stated
  // reason, staff read that reason and not that the rest is saved; without an answer the step says so. The files message
  // comes only once the server has the rest.
  const OLD_PRICE_REFUSED = { status: 409, contentType: "application/json", body: JSON.stringify({ status: "conflict",
    selections: [{ source_basis_line_id: line.id, status: "refused", reason: "not_in_catalogue" }] }) };
  for (const [name, answered, reason] of [["aRefusedConfirmIsNotCalledSaved", OVER_A_LIMIT, LIMIT_WORDS],
    ["aRefusedOldPriceIsNotCalledSaved", OLD_PRICE_REFUSED, "The old price could not be restored for"], ["aConfirmWithoutAnAnswerIsNotCalledSaved", null, "The connection was interrupted"]]) {
    await scenarioStep(name, () => inBrowser(async (page) => {
      const own = await ownQuoteReadyToConfirm(page);
      const out = result[name] = {};
      await setLogo(page, "new-logo", 99);
      await openTab(page, "basis");
      // A line X'd and ticked again asks for its price at Confirm.
      for (const tag of ["Exclude", "Include"]) {
        await (await run.basisControl(page, line.id, `.basis-line-tag-button[data-basis-tag="${tag}"]`)).click();
        await idle(page);
      }
      await watchWords(page);
      let answer = null;
      await page.route("**/api/quote-sessions/pricing-selections", async (route) => {
        if (answer) return route.fallback();
        await new Promise((resolve) => { answer = resolve; });
        return answered ? route.fulfill(answered) : route.abort();
      });
      await run.confirm(page, { goOn: false });
      const asked = Date.now();
      while (!answer && Date.now() - asked < 30000) await page.waitForTimeout(50);
      if (!answer) throw new Error("Confirm did not ask for the prices");
      out.reading = await page.evaluate(() => Boolean(draftFileContents.reading));
      await page.waitForFunction(() => !draftFileContents.reading, null, { timeout: 30000 });
      answer();
      await idle(page);
      await page.waitForTimeout(600);
      const quoteWords = async () => (await wordsSeen(page)).filter((words) => !words.startsWith("Preparing Output"));
      out.step = await page.evaluate(() => (stepMessagePopup.isOpen() ? stepMessagePopup.popup.textContent.replace(/\s+/g, " ").trim() : ""));
      out.confirm = await quoteWords();
      await closeBox(page);
      await stepTab(page, "customer");
      await page.locator("#projectTitleEditor").fill("Synthetic words after a Confirm");
      await idle(page);
      await page.waitForTimeout(400);
      out.title = (await serverQuote(page, own.id)).customer_summary.project_name;
      out.afterwards = await quoteWords();
      check(name, out.reading && out.step.includes(reason) && !out.confirm.length && out.afterwards.join() === "files" && out.title === "Synthetic words after a Confirm", out);
    }));
  }

  stepGroup = "logout";
  // Logout is one more way off the quote (#209 row 11): a file change the server lacks is saved first, or asked about.
  const LAST_CHANGES = "Your last changes to this quote are not saved and will be lost.";
  const signedInAgain = async (page, logout) => { await logout.signInAgain(run.server.baseUrl); return serverFiles(page); };
  await scenarioStep("aFileAddedThenLogoutIsSaved", () => inBrowser(async (page) => {
    const logout = new LogoutPage(page);
    await run.openDashboardQuote(page, quote);
    await addFile(page, "new-render", 41);
    const out = result.addedThenLogout = { pressed: await logout.press() };
    out.server = await signedInAgain(page, logout);
    check("aFileAddedThenLogoutIsSaved", out.pressed.signedOut && same(out.server, withNewRender), out);
  }));

  await scenarioStep("aFileStillBeingReadIsSavedAtLogout", () => inBrowser(async (page) => {
    const logout = new LogoutPage(page);
    await run.openDashboardQuote(page, quote);
    await stepTab(page, "images");
    await readSlowly(page, 5000);
    await page.locator("#imageInput").setInputFiles(await picture(page, "new-render", 41));
    const out = result.readAtLogout = { files: await page.evaluate(() => state.images.length), pressed: await logout.press() };
    out.server = await signedInAgain(page, logout);
    check("aFileStillBeingReadIsSavedAtLogout", out.files === 2 && out.pressed.signedOut && out.pressed.savingShown === "Saving your quote"
      && same(out.server, withNewRender), out);
  }));

  // The logo's own save went without the file list, as the server gave no files then; it answers by the time of Logout.
  await scenarioStep("anOwedLogoIsSavedAtLogoutOnceTheServerAnswers", () => inBrowser(async (page) => {
    const logout = new LogoutPage(page);
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await setLogo(page, "new-logo", 99);
    await stepTab(page, "customer");
    const out = result.owedLogo = { midway: await serverFiles(page) };
    outage.restored();
    out.pressed = await logout.press();
    out.server = await signedInAgain(page, logout);
    check("anOwedLogoIsSavedAtLogoutOnceTheServerAnswers", same(out.midway, original) && out.pressed.signedOut
      && same(out.server, [...original.slice(0, 2), "logo=new-logo"]), out);
  }));

  await scenarioStep("anUnsavedFileAsksAtLogout", () => inBrowser(async (page) => {
    const logout = new LogoutPage(page);
    const outage = await refreshWithoutFiles(page, { lost: allLost });
    await setLogo(page, "new-logo", 99);
    await closeFilesNotice(page);
    const out = result.unsavedLogo = { pressed: await logout.press() };
    await logout.cancel();
    out.cancelled = { ...await logout.stays(), logo: (await view(page)).logo };
    await logout.press();
    await logout.anyway();
    out.left = await logout.leftBehind();
    outage.restored();
    out.server = await signedInAgain(page, logout);
    check("anUnsavedFileAsksAtLogout", logout.asks(out.pressed, LAST_CHANGES, /^Any files or logo you added, replaced or removed may not be saved yet, because the files already saved with this quote could not be read\. /) && out.cancelled.signedIn
      && out.cancelled.logo === "new-logo" && !out.left.length && same(out.server, original), out);
  }));

  result.failed = failed;
  if (failed.length) throw new Error("saved file list checks failed: " + JSON.stringify(failed));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
