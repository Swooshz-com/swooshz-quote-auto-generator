// A finished quote stays finished (#250): a save that staff did not cause never takes its total or its files away.
// Each part is a run of its own. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { fingerprint } from "./lib/quote-flow-steps.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";

// Download Excel and View PDF, refused because the pricing reference changed, then Back to Dashboard.
async function refused(checks) {
  let id = "";
  for (const button of ["#sideDownloadButton", "#sideViewPdfButton"]) {
    if (id) await checks.flow.openBrowser();
    id = await checks.finished();
    const kept = await checks.keeps(id);
    await checks.flow.toDashboard();
    await checks.open(id, "output");
    await checks.changeReference();
    await checks.page.locator(button).click();
    await checks.saidSomething(/pricing reference changed/, `${button} does not say why`);
    await checks.flow.toDashboard();
    await kept(`${button}, refused, and Back to Dashboard`);
  }
  // What staff change themselves is saved, and then the total goes until the prices are confirmed again.
  await checks.open(id);
  await checks.changeKnownDetails();
  await checks.flow.toDashboard();
  const changed = await checks.quote(id);
  checks.expect([changed.draft_state.quoteDetails.project.known_details, changed.commercials.grand_total], ["Changed synthetic details", null], "what staff changed is not saved");
}

// What the message of a changed or deleted price list says of the files the Dashboard still has, and that it is so (#167 row 23).
const saysIssued = (names, them) => new RegExp(` The Dashboard still has this quote's issued ${names}; choosing a pricing reference and pressing Next removes ${them}\\. Code: PRICING_REFERENCE_UNAVAILABLE\\.$`);
async function issuedFiles(checks, id) {
  const { exports: { xlsx, pdf } } = await checks.quote(id);
  return [xlsx, pdf].map((file) => Boolean(file.exists && file.url));
}

async function issued(checks) {
  const { flow } = checks;
  const words = saysIssued("Excel and PDF", "them");
  const both = await checks.finished();
  await flow.pdf();
  await flow.toDashboard();
  await checks.open(both, "output");
  await checks.changeReference();
  await checks.page.locator("#sideDownloadButton").click();
  await checks.saidSomething(words, "a changed price list does not say where the Excel and the PDF are");
  await flow.refresh();
  await checks.saidSomething(words, "after a refresh it does not say where they are");
  checks.expect(await issuedFiles(checks, both), [true, true], "the Dashboard does not have the files the message names");
  await flow.openBrowser();
  await checks.open(both);
  await checks.page.waitForFunction(() => !appIsBusy() && !elements.stepMessagePopup.hidden, null, { timeout: 60000 });
  checks.expect(words.test(await checks.said()), true, "the quote opened again does not say where they are");
  await flow.chooseReferenceAgain();
  checks.expect([await checks.said(), await issuedFiles(checks, both)], ["", [false, false]], "the files stay after the choice and Next, or the message does");
}

// A quote without any file, then one with its Excel alone whose price list is deleted, and another list chosen for it.
async function issuedLess(checks) {
  const { flow, run } = checks;
  await checks.priced();
  await flow.idle();
  await checks.changeReference();
  await checks.page.locator("#sideDownloadButton").click();
  const said = await checks.saidSomething(/pricing reference changed/, "a quote without files does not say why it waits");
  checks.expect(/Dashboard|issued/.test(said), false, `a quote without files speaks of them: ${said}`);

  await flow.openBrowser();
  const id = await checks.finished();
  const addAsAnother = await checks.deleteReference();
  await checks.page.locator("#sideViewPdfButton").click();
  await checks.saidSomething(saysIssued("Excel", "it"), "a deleted price list does not say where the Excel is");
  await addAsAnother("another-reference");
  await flow.refresh();
  await checks.saidSomething(saysIssued("Excel", "it"), "with another price list to choose it does not say where the Excel is");
  await run.openPanel(checks.page, "images");
  await checks.page.locator("#profileSelect").selectOption("company::another-reference");
  await checks.page.locator("#sideNextButton").click();
  await checks.page.locator("#confirmQuoteDependencyChangeButton").waitFor({ timeout: 30000 });
  checks.expect(await issuedFiles(checks, id), [true, false], "the Excel is gone before staff said to go on");
  await checks.page.locator("#confirmQuoteDependencyChangeButton").click();
  await checks.page.locator("#analysisConfirmStartButton").waitFor({ timeout: 30000 });
  await flow.idle();
  checks.expect([await checks.said(), await issuedFiles(checks, id)], ["", [false, false]], "the Excel stays after another price list and Next, or the message does");
}

// Whether the message on the screen names the issued files.
const namesIssued = async (checks) => /The Dashboard still has this quote's issued/.test(await checks.said());

// In the page: nothing waits to be saved or answered.
const SAVED = () => !quoteSessionDraftSaveTimer && !ownQuoteSaves.unanswered() && !appIsBusy();

// Waits until the server ended this quote's files.
async function filesEnded(checks, id) {
  const end = Date.now() + 40000;
  while (Date.now() < end && (await issuedFiles(checks, id)).some(Boolean)) await checks.page.waitForTimeout(500);
  return issuedFiles(checks, id);
}

// A finished quote opened from the Dashboard on this step, whose price list then changed. Its message is open once Download
// Excel was refused on Output.
async function waiting(checks, panel) {
  const id = await checks.finished();
  await checks.flow.toDashboard();
  await checks.open(id, panel);
  await checks.changeReference();
  if (panel === "output") {
    await checks.page.locator("#sideDownloadButton").click();
    await checks.page.waitForFunction(() => !appIsBusy() && !elements.stepMessagePopup.hidden, null, { timeout: 60000 });
    await checks.flow.idle();
    checks.expect([await namesIssued(checks), await issuedFiles(checks, id)], [true, [true, false]], "a quote staff changed nothing of does not say where its Excel is");
  }
  return id;
}

// A change of staff's own ends the files too, so the message names them only while nothing was changed (#167 row 23).
async function issuedEdited(checks) {
  const { flow } = checks;
  let id = await waiting(checks, "customer");
  await checks.changeProjectNumber();
  await checks.page.waitForFunction(() => !appIsBusy() && !elements.stepMessagePopup.hidden, null, { timeout: 60000 });
  checks.expect([await namesIssued(checks), /pricing reference changed/.test(await checks.said())], [false, true], "after an edit on Customer the message still names the files, or is gone");
  await flow.toDashboard();
  checks.expect(await issuedFiles(checks, id), [false, false], "the edit on Customer was not saved");

  await flow.openBrowser();
  id = await waiting(checks, "output");
  await checks.page.waitForTimeout(3000);
  checks.expect(await namesIssued(checks), true, "the message stops naming the files although staff changed nothing");
  await checks.run.openPanel(checks.page, "images");
  checks.expect(await namesIssued(checks), true, "the message stops naming the files at a step change");
  const details = checks.page.locator("#knownDetails");
  const was = await details.inputValue();
  await details.fill("Changed synthetic details");
  checks.expect([await namesIssued(checks), /pricing reference changed/.test(await checks.said())], [false, true], "an open message still names the files after an edit on Upload, or is gone");
  const ended = await filesEnded(checks, id);
  await checks.page.waitForFunction(SAVED, null, { timeout: 40000 });
  checks.expect([await namesIssued(checks), ended], [false, [false, false]], "once the edit is saved the message names the files again, or they stay");
  await details.fill(was);
  checks.expect(await namesIssued(checks), false, "an edit undone after it was saved names files that are gone");

  // The same from Next, pressed with nothing chosen: that is another message.
  await flow.openBrowser();
  await waiting(checks, "output");
  await checks.run.openPanel(checks.page, "images");
  await checks.closeMessage();
  await checks.page.locator("#sideNextButton").click({ force: true });
  await checks.page.waitForTimeout(1500);
  checks.expect([await checks.page.evaluate(() => stepMessagePopup.source), await namesIssued(checks)], ["blocked_step", true], "Next with nothing chosen does not say where the Excel is");
  await checks.page.locator("#knownDetails").fill("Changed synthetic details");
  checks.expect([await namesIssued(checks), /pricing reference changed/.test(await checks.said())], [false, true], "the message of Next still names the files after an edit, or is gone");
}

// A design file added on Upload, and taken off again: then the quote is as it was.
async function addDesign({ run, page }) {
  const held = await page.evaluate(() => state.images.length);
  await page.locator("#imageInput").setInputFiles([{ name: "synthetic-added.png", mimeType: "image/png", buffer: await run.png(page, 640, 480) }]);
  await page.waitForFunction((was) => state.images.length === was + 1, held, { timeout: 30000 });
}
const takeDesignOff = ({ page }) => page.locator('[aria-label="Remove synthetic-added.png"]').click();

// A save that is refused, one that is answered, and one whose answer is lost: the message names the files only where the
// Dashboard has them. A design file changed on Upload leaves the Excel there; an edit ends it, also one that is undone.
async function issuedUnsaved(checks) {
  const { page } = checks;
  const route = "**/api/quote-sessions";
  const id = await waiting(checks, "output");
  await checks.run.openPanel(page, "images");
  const posts = (answer) => async (sent) => (sent.request().method() === "POST" ? answer(sent) : sent.fallback());
  const refuse = posts((sent) => sent.fulfill({ status: 429, contentType: "application/json", body: JSON.stringify({ error_code: "RATE_LIMITED", errors: ["Synthetic"] }) }));
  await page.route(route, refuse);
  await addDesign(checks);
  await page.waitForTimeout(2500);
  checks.expect([await namesIssued(checks), await issuedFiles(checks, id)], [false, [true, false]], "a change whose save was refused still names the files");
  await page.unroute(route, refuse);
  await page.waitForFunction(SAVED, null, { timeout: 40000 });
  checks.expect([await namesIssued(checks), await issuedFiles(checks, id)], [true, [true, false]], "the added design saved, the message does not name the Excel again, or it is gone");
  await takeDesignOff(checks);
  await page.waitForFunction(SAVED, null, { timeout: 40000 });
  checks.expect([await namesIssued(checks), await issuedFiles(checks, id)], [true, [true, false]], "the design taken off and saved, the message does not name the Excel again, or it is gone");

  // The server took the edit, and this page never heard so.
  const lose = posts(async (sent) => { await sent.fetch(); await sent.abort(); });
  const details = page.locator("#knownDetails");
  const was = await details.inputValue();
  await page.route(route, lose);
  await details.fill("Changed synthetic details");
  const ended = await filesEnded(checks, id);
  checks.expect([await namesIssued(checks), ended], [false, [false, false]], "an edit whose answer was lost still names the files");
  await details.fill(was);
  await page.waitForTimeout(500);
  checks.expect(await namesIssued(checks), false, "an edit undone after the server took it names files that are gone");
  await page.unroute(route, lose);
  await page.waitForTimeout(3000);
  checks.expect([await namesIssued(checks), await issuedFiles(checks, id)], [false, [false, false]], "once the server answers again the message names files that are gone");
}

// Another window changed the quote. This page learns it when its own next save is refused, and then no longer speaks of the
// files, also when staff undo what they changed here and refresh.
async function issuedElsewhere(checks) {
  const { page } = checks;
  const id = await waiting(checks, "output");
  const other = await page.context().newPage();
  await other.goto(checks.run.server.baseUrl);
  await other.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
  await checks.run.openDashboardQuote(other, id);
  await checks.run.openPanel(other, "images");
  await other.locator("#knownDetails").fill("Changed elsewhere");
  checks.expect(await filesEnded(checks, id), [false, false], "the other window's change was not saved");
  await other.close();
  await checks.run.openPanel(page, "images");
  await addDesign(checks);
  await page.waitForFunction(() => state.pricingDraftVersion === false, null, { timeout: 30000 });
  checks.expect(await namesIssued(checks), false, "a quote changed in another window still names its files after this page's save was refused");
  await page.locator("#excelGeneratingCloseButton").click();
  await takeDesignOff(checks);
  await page.waitForTimeout(1000);
  checks.expect(await namesIssued(checks), false, "the change undone here, the message names files that the other window's change ended");
  await page.reload();
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
  await page.waitForTimeout(1500);
  checks.expect(await namesIssued(checks), false, "after a refresh the message names files that the other window's change ended");
}

// Quotes finished on the release before, by its own page and server, under each Sort by. That page saved the rows in the
// order they were shown in. Among them: a quote in another currency with a PDF, photos, a title cut at a space, a
// crossed-out line, a deleted row, typed prices, a reworded row and a copy.
async function release(checks) {
  const quotes = await checks.releaseQuotes();
  for (const [name, id] of Object.entries(quotes)) {
    const kept = await checks.keeps(id, { files: true });
    // Next through the steps, with nothing changed.
    await checks.open(id, "customer");
    await checks.flow.nextToOutput();
    await checks.flow.toDashboard();
    await kept(`Next as far as Output, on a quote finished with ${name},`);
    for (const button of ["#sideDownloadButton", "#sideViewPdfButton"]) {
      await checks.open(id, "output");
      const { items } = await checks.changeReference();
      await checks.page.locator(button).click();
      await checks.saidSomething(/pricing reference changed/, `${button} does not say why`);
      await checks.flow.toDashboard();
      await kept(`${button}, refused, on a quote finished with ${name},`); // its files stay as issued (#167 row 12)
      await checks.flow.changeReference({ items }); // for the next quote, which has to open without a review
    }
    await checks.flow.openBrowser();
  }
  // What staff change on such a quote is saved.
  await checks.open(quotes.name);
  await checks.changeProjectNumber();
  await checks.flow.toDashboard();
  const changed = await checks.quote(quotes.name);
  checks.expect([changed.draft_state.quoteDetails.project_number, changed.status.quote_generated], ["SQ-CHANGED", false], "what staff changed on it is not saved");
}

// A page that no longer knows what the saved quote held, and learns that its prices need a review.
async function lost(checks) {
  let id = await checks.finished();
  let kept = await checks.keeps(id);
  // The save before a Re-Analyse got no answer.
  await checks.dropped("**/api/quote-sessions", async () => {
    await checks.reanalyse();
    await checks.saidSomething(/Code: CONNECTION_LOST/, "a lost save does not say so");
  });
  await checks.changeReference();
  await checks.flow.refresh();
  await checks.notBusy();
  await checks.flow.toDashboard();
  await kept("a lost save, a refresh and Back to Dashboard");

  // View PDF pressed and the tab closed while it was made; later the sign-in had ended as Re-Analyse was pressed.
  await checks.flow.openBrowser();
  id = await checks.finished();
  await checks.page.route("**/api/jobs", (route) => (route.request().method() === "POST" ? null : route.fallback()));
  await checks.page.locator("#sideViewPdfButton").click();
  await checks.page.waitForTimeout(1500);
  await checks.flow.openBrowser();
  kept = await checks.keeps(id);
  await checks.open(id);
  await checks.changeReference();
  await checks.page.context().clearCookies();
  await checks.reanalyse();
  await checks.page.waitForURL((url) => url.pathname === "/login", { timeout: 30000 });
  await checks.flow.signInAgain();
  await checks.notBusy();
  await checks.flow.toDashboard();
  await kept("a sign-in that ended at Re-Analyse, and Back to Dashboard");
}

// An analysis whose start got no answer, too old to follow when the page is opened again.
async function old(checks) {
  const id = await checks.finished();
  const kept = await checks.keeps(id);
  await checks.page.route("**/api/jobs", (route) => (route.request().method() === "POST" ? route.abort() : route.fallback()));
  await checks.reanalyse();
  await checks.page.waitForFunction(() => state.activeJob?.type === "draft" && state.activeJob.phase === "starting", null, { timeout: 30000 });
  await checks.page.waitForTimeout(1000);
  await checks.page.unroute("**/api/jobs");
  await checks.changeReference();
  await checks.page.addInitScript(() => {
    if (sessionStorage.getItem("aged")) return;
    sessionStorage.setItem("aged", "1");
    for (const key of Object.keys(localStorage)) {
      let value = null;
      try { value = JSON.parse(localStorage.getItem(key)); } catch { /* not one of the page's records */ }
      if (!value?.activeJob) continue;
      value.activeJob.startedAt = new Date(Date.now() - 40 * 60000).toISOString();
      localStorage.setItem(key, JSON.stringify(value));
    }
  });
  await checks.flow.refresh();
  await checks.notBusy();
  await checks.flow.toDashboard();
  await kept("an analysis too old to follow, and Back to Dashboard");

  // Neither the start nor any question after it reached the server. The quote is there; the run is not.
  await checks.flow.openBrowser();
  const next = await checks.finished();
  await checks.flow.toDashboard();
  await checks.open(next);
  const offline = (route) => route.abort();
  await checks.page.route("**/api/jobs**", offline);
  await checks.page.route("**/api/jobs/**", offline);
  await checks.reanalyse();
  await checks.saidSomething(/Code: (CONNECTION_LOST|RESULT_NOT_READY)/, "an analysis that got no answer does not say so");
  await checks.page.unroute("**/api/jobs**", offline);
  await checks.page.unroute("**/api/jobs/**", offline);
  await checks.flow.refresh();
  await checks.saidSomething(/^The analysis did not start, or its result is no longer there\. /, "a start that never reached the server is called failed, or a lost run or quote");
}

// A file still being made when the sign-in ends is finished by the server, and stays there after signing in again.
async function signedOut(checks) {
  const { run, flow } = checks;
  for (const [kind, button] of [["xlsx", "#sideDownloadButton"], ["pdf", "#sideViewPdfButton"]]) {
    if (kind === "pdf") await flow.openBrowser();
    await checks.priced();
    await flow.idle();
    const id = await flow.quoteId();
    const { page } = flow;
    // The page is still waiting for the file when its sign-in ends.
    let answer;
    const ended = new Promise((resolve) => { answer = resolve; });
    await page.route(/\/api\/jobs\/[^/]+$/, async (route) => { await ended; await route.fallback().catch(() => {}); });
    await page.locator(button).click();
    await page.waitForFunction(() => state.activeJob?.phase === "running" && state.activeJob.type !== "draft", null, { timeout: 30000 });
    const made = async () => (await checks.quote(id)).exports[kind];
    for (let waited = 0; !(await made()).exists && waited < 90; waited += 1) await page.waitForTimeout(1000);
    checks.expect((await made()).exists, true, `the server did not finish the ${kind}`);
    const status = await page.evaluate(() => fetch("/logout", { method: "POST", headers: { [state.csrfHeaderName]: state.csrfToken } }).then((response) => response.status));
    checks.expect(status < 400, true, `the sign-in did not end: ${status}`);
    answer();
    await page.waitForURL((url) => ["/login", "/signed-out"].includes(url.pathname), { timeout: 30000 });
    await new LogoutPage(page).signInAgain(run.server.baseUrl);
    await LogoutPage.booted(page);
    await page.waitForTimeout(2500);
    const { exports, status: saved, commercials } = await checks.quote(id);
    checks.expect([exports[kind].exists, exports[kind].stale, saved.draft_modified, saved.quote_generated, commercials.grand_total > 0], [true, false, false, true, true],
      `the finished ${kind} went away with the sign-in`);
  }
}

// Settings changes (change, which returns what puts it back) while a file is being made. The run gives its file, and the
// quote keeps its total, Generated and that file however staff then leave the page, as they changed nothing (#167, #429).
async function whileMade(checks, change, ways, { totalStays = false } = {}) {
  const { flow, run } = checks;
  let last, putBack = () => {};
  for (const [kind, button] of [["xlsx", "#sideDownloadButton"], ["pdf", "#sideViewPdfButton"]]) {
    for (const [what, { before, after, then }] of Object.entries(ways)) {
      await putBack(); // before the page opens that has to list it
      if (last) await flow.openBrowser();
      await checks.priced();
      await flow.idle();
      const { page } = checks;
      const id = await flow.quoteId();
      const { commercials: { grand_total: total } } = await checks.quote(id);
      const keeps = async (how) => {
        await page.waitForTimeout(1200);
        const { commercials, status, exports } = await checks.quote(id);
        const file = exports[kind].url && await page.request.get(new URL(exports[kind].url, run.server.baseUrl).href);
        checks.expect([commercials.grand_total, status.quote_generated, status.draft_modified, file && [file.status(), fingerprint(await file.body())[1]]],
          [total, true, false, [200, exports[kind].sha256]], `${kind}, ${what}: ${how} changed the finished quote`);
      };
      await checks.whileMaking(button, async () => {
        if (before) await page.reload();
        putBack = await change();
        if (after) await page.reload();
      });
      // A page that was refreshed says that the file is ready, and gives it from there. So does every View PDF.
      await page.waitForFunction((name) => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && state[name], kind === "pdf" ? "pdfFile" : "downloadFile", { timeout: 180000 });
      await flow.idle();
      await keeps("the run");
      await checks.closeMessage();
      if (before || after || kind === "pdf") {
        const given = page.context().waitForEvent("response", { predicate: (response) => new RegExp(`/${kind}\\?`).test(response.url()), timeout: 30000 });
        await page.locator("#excelGeneratingActionButton").click();
        checks.expect((await given).status(), 200, `${kind}, ${what}: the button of the "ready" box does not give the file`);
        await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 30000 });
      }
      for (const [how, leave] of Object.entries(then)) {
        await leave(flow);
        await checks.notBusy();
        await keeps(how);
      }
      last = { id, total };
    }
  }
  // What staff change themselves is saved, and ends the files and, in a pricing review, the total.
  await flow.openBrowser();
  await checks.open(last.id);
  await checks.changeKnownDetails();
  await flow.toDashboard();
  const { draft_state: { quoteDetails }, commercials, status, exports } = await checks.quote(last.id);
  checks.expect([quoteDetails.project.known_details, commercials.grand_total, status.quote_generated, Boolean(exports.xlsx.exists || exports.pdf.exists)],
    ["Changed synthetic details", totalStays ? last.total : null, false, false], "what staff changed is not saved, or its files stay");
}

const refresh = (flow) => flow.refresh();
const toDashboard = (flow) => flow.toDashboard();
const REFRESHED_AFTER_IT = { "a change, then a refresh, while it was made": { after: true, then: { "a refresh": refresh } } };
const LEAVING = {
  "a change": { then: { "Back to Dashboard": toDashboard } },
  ...REFRESHED_AFTER_IT,
  "a refresh, then a change, while it was made": { before: true, then: { "a refresh": refresh, "Back to Dashboard": toDashboard } },
};

const listChanged = (checks) => whileMade(checks, async () => { await checks.changeReference(); return () => {}; }, LEAVING);
const listDeleted = (checks) => whileMade(checks, () => checks.deleteReference(), LEAVING);
// A deleted company profile makes no pricing review: only a page that was opened after it is gone saves the quote without it.
async function profileDeleted(checks) {
  await checks.makeProfile();
  await whileMade(checks, async () => { await checks.deleteProfile(); return () => checks.makeProfile(); }, REFRESHED_AFTER_IT, { totalStays: true });
}

// The company profile of a finished quote is deleted.
async function profile(checks) {
  await checks.makeProfile();
  const ids = [await checks.finished()];
  await checks.flow.toDashboard();
  ids.push(await checks.finished());
  await checks.flow.toDashboard();
  await checks.deleteProfile();
  await checks.flow.openBrowser();
  for (const [index, button] of ["#sideDownloadButton", "#sideViewPdfButton"].entries()) {
    const kept = await checks.keeps(ids[index], { files: true });
    await checks.open(ids[index], "output");
    await checks.page.locator(button).click();
    await checks.saidSomething(/Code: PROFILE_UNAVAILABLE/, `${button} does not say why`);
    await kept(`${button}, refused for its deleted profile,`);
    await checks.flow.toDashboard();
    await kept(`${button}, refused for its deleted profile, and Back to Dashboard`);
  }
  // A change of staff's own is saved, under the name the quote itself gives.
  await checks.open(ids[0]);
  await checks.changeProjectNumber();
  await checks.flow.toDashboard();
  checks.expect((await checks.quote(ids[0])).quote_company_profile.display_name, "Synthetic Quote Company", "a quote is shown under a company it never used");
}

await new FinishedQuoteChecks("finished-quote-kept").runPart({ refused, issued, issuedLess, issuedEdited, issuedUnsaved, issuedElsewhere, release, lost, old, signedOut, profile, listChanged, listDeleted, profileDeleted });
