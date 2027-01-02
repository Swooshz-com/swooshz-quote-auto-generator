// Bad answers are never taken as real (#209). A web proxy's page, a cut-short answer, one without its rows or with fewer
// of them, or a 404 that is not the app's is a failure: Confirm pricing, Back to Dashboard deleting an unfinished quote,
// and saving or deleting a quote template, a company profile or a pricing reference, or its template tag, each keep what
// staff had and say so, and work once the app answers again.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import fs from "node:fs/promises";
import path from "node:path";
import { AnalysisCases, card, outcome, settled } from "./lib/analysis-cases.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("bad-answers");
const templatesRun = new SyntheticQuoteRun("bad-answers-templates");
const lines = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos",
    keyword: "synthetic-lighting-and-av-synthetic-spotlight-6-inch" },
];
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: lines.map(({ id, section, text, quantity, unit, keyword }) => ({ id: `section-${id}`, title: section,
    lines: [{ id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword }] })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };

// A catalogue file for a new pricing reference, and the mock AI's reading of it.
const newReferenceRows = ["Synthetic display", "Synthetic speaker"].map((description, index) => ({ section: "Synthetic AV", description, unit_hint: "nos",
  internal_cost: 80 + index, markup_multiplier: 1.25, remarks: index ? ["Synthetic note, kept", "Second note"] : [], aliases: [], category_order: 1, item_order: index + 1,
  source_row_index: null, warning: null, status: null }));
const NEW_REFERENCE_CSV = ["Category,Item,Unit,Cost,Markup", ...newReferenceRows.map((row) => `Synthetic AV,${row.description},nos,${row.internal_cost},1.25`)].join("\n");
scenario.pricing_import = { currency: "SGD", items: newReferenceRows };

const only = process.argv[2] || "";
const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};
// One case's failure (a wait that times out on the old build) is recorded and the next case still runs.
const scenarioStep = async (name, body) => {
  if (!name.includes(only)) return;
  try { await body(); } catch (error) { check(name, false, String(error?.message || error).slice(0, 600)); }
};
// Each page is its own client for the per-minute request limits.
let clients = 0;
const withPage = async (body) => {
  clients += 1;
  const page = await run.signedInPage({ address: `198.51.100.${clients}` });
  try {
    await body(page);
  } finally {
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await page.context().close();
  }
};

const PROXY_PAGE = "<!doctype html><title>Synthetic proxy</title><h1>The service is not answering</h1>";
const proxyPage = (status) => (route) => route.fulfill({ status, contentType: "text/html", body: PROXY_PAGE });
const json = (status, body) => (route) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
// The app's own answer, thinned on the way back.
const changed = (change) => async (route) => route.fulfill({ json: change(await (await route.fetch()).json()) });
const cutShort = (text) => (route) => route.fulfill({ status: 200, contentType: "application/json", body: text });
const BAD_ANSWERS = {
  proxyPage200: proxyPage(200),
  emptyObject: json(200, {}),
  cutShort: cutShort('{"status": "sav'),
  proxyNotFound: proxyPage(404),
  proxyJsonNotFound: json(404, { message: "no Route matched with those values" }),
  gateway502: proxyPage(502),
};

// The server does it, and its answer is lost on the way back.
const DONE_BUT_LOST = {
  cut200: async (route) => { const real = await route.fetch(); return route.fulfill({ status: 200, contentType: "application/json", body: (await real.text()).slice(0, 8) }); },
  gateway502: async (route) => { await route.fetch(); return proxyPage(502)(route); },
  dropped: async (route) => { await route.fetch(); return route.abort("connectionreset"); },
};

const idle = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy()
  && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const free = (page) => page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
// Back to Dashboard on a quote whose files were all taken out asks first: it is deleted.
const leaveAnyway = async (page) => {
  await page.locator("#backToDashboardButton").click();
  await page.locator("#confirmResetDraftButton", { hasText: "Leave anyway" }).click();
};
const dialog = (page) => page.evaluate(() => {
  const modal = document.querySelector("#excelGeneratingModal");
  return modal && !modal.hidden ? document.querySelector("#excelGeneratingTitle").innerText.trim() : "";
});
const basis = (page) => page.evaluate(() => ({
  confirmed: state.basisConfirmed, panel: state.activeSidePanel, output: state.outputRows.map((row) => row.source_basis_line_id),
  items: JSON.stringify(state.lineItems.map((row) => [row.source_basis_line_id, row.quantity, row.pricing_authority?.variant || ""])),
}));
const said = (page) => page.evaluate(() => [elements.aiFailureBanner.hidden ? "" : elements.aiFailureBanner.innerText.trim(),
  document.querySelector("#stepMessagePopup")?.hidden === false ? document.querySelector("#stepMessagePopup").innerText.trim() : ""].filter(Boolean).join(" | "));

async function confirmPricing() {
  // Each case starts from the quote as the analysis left it, every line ticked.
  const confirmCase = (name, path, answer, prepare = async () => {}) => scenarioStep(`confirmKeepsTheQuote:${name}`, () => withPage(async (page) => {
    await run.buildToBasis(page);
    await run.tickOpenLines(page);
    await prepare(page);
    await idle(page);
    const before = await basis(page);
    let answered = 0;
    await page.route(`**${path}`, (route) => { answered += 1; return answer(route); });
    await run.confirm(page, { goOn: false });
    await free(page);
    const after = await basis(page);
    const message = await said(page) || await dialog(page);
    await page.unroute(`**${path}`);
    const detail = { answered, before, after, message };
    let confirmsLater = true;
    // After a lost selection answer staff reopen the saved quote; any other Confirm is pressed again.
    if (path === NORMALIZE && !after.confirmed) {
      await run.confirm(page, { goOn: false });
      await free(page);
      detail.later = await basis(page);
      confirmsLater = detail.later.confirmed && lines.every((line) => detail.later.output.includes(line.id));
    }
    check(`confirmKeepsTheQuote:${name}`, answered === 1 && !after.confirmed && after.panel === "basis" && !after.output.length
      && after.items === before.items && Boolean(message) && confirmsLater, detail);
  }));
  const NORMALIZE = "/api/line-items/normalize";
  const fewerRows = changed((body) => ({ ...body, line_items: body.line_items.filter((row) => row.source_basis_line_id !== "carpet") }));
  const twiceTheOtherRow = changed((body) => ({ ...body, line_items: body.line_items.map((row) => (row.source_basis_line_id === "carpet"
    ? body.line_items.find((other) => other.source_basis_line_id !== "carpet") : row)) }));
  for (const [name, answer] of Object.entries(BAD_ANSWERS)) await confirmCase(name, NORMALIZE, answer);
  await confirmCase("noRows", NORMALIZE, json(200, { status: "normalized" }));
  await confirmCase("emptyRows", NORMALIZE, changed((body) => ({ ...body, line_items: [] })));
  await confirmCase("fewerRows", NORMALIZE, fewerRows);
  await confirmCase("sameCountWrongRow", NORMALIZE, twiceTheOtherRow);
  // A line X'd and ticked back in goes through the selection request, whose answer carries every row too.
  await confirmCase("selectionFewerRows", "/api/quote-sessions/pricing-selections", fewerRows, async (page) => {
    await run.tag(page, "spotlight", "Exclude");
    await run.openPanel(page, "images");
    await idle(page);
    await run.openPanel(page, "basis");
    await run.tag(page, "spotlight", "Include");
  });
  // An X'd line's row comes back with the others: the answer is whole and Confirm goes on.
  await scenarioStep("confirmWithAnExcludedLine", () => withPage(async (page) => {
    await run.buildToBasis(page);
    await run.tag(page, "spotlight", "Exclude");
    await run.tickOpenLines(page);
    await run.confirm(page, { goOn: false });
    await page.locator("#customerDetailsPanel").waitFor({ state: "visible", timeout: 60000 });
    await free(page);
    const after = await basis(page);
    check("confirmWithAnExcludedLine", after.confirmed && after.panel === "customer" && after.output.includes("carpet") && !after.output.includes("spotlight"), after);
  }));
  // A row the server leaves out on purpose is named in `unquoted_line_ids`, and that answer is whole: Confirm goes on. The
  // server leaves out a row with no text, price or pricing keyword, so the spotlight row is sent without them and the
  // server's own answer names it. It does so for a quote with its own company profile (a new one's rows are made from its
  // Quote Basis lines), so this is the Confirm after Quote Company.
  await scenarioStep("confirmWithARowTheServerLeavesOut", () => withPage(async (page) => {
    await run.buildToBasis(page);
    await run.tickOpenLines(page);
    await run.confirm(page);
    await idle(page);
    await run.openPanel(page, "basis");
    const named = [];
    await page.route(`**${NORMALIZE}`, async (route) => {
      const body = route.request().postDataJSON();
      body.line_items = body.line_items.map((row) => (row.source_basis_line_id === "spotlight"
        ? { ...row, description: "", pricing_keyword: "", display_price: "" } : row));
      const answer = await route.fetch({ postData: JSON.stringify(body) });
      const data = await answer.json();
      named.push(...(data.unquoted_line_ids || []));
      return route.fulfill({ response: answer, json: data });
    });
    await run.confirm(page, { goOn: false });
    await page.locator("#customerDetailsPanel").waitFor({ state: "visible", timeout: 60000 });
    await free(page);
    const after = await basis(page);
    check("confirmWithARowTheServerLeavesOut", named.includes("spotlight") && after.confirmed && after.panel === "customer"
      && after.output.includes("carpet"), { named, after });
  }));
}

// Back to Dashboard from a quote whose files were removed deletes it on the server: only the app's own word counts.
async function backFromAnUnfinishedQuote() {
  const unfinishedQuote = async (page) => {
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageInput").setInputFiles([{ name: "render.png", mimeType: "image/png", buffer: await run.png(page, 400, 300) }]);
    await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });
    await page.locator("#knownDetails").fill("Unfinished synthetic project");
    await page.locator("#sideNextButton").click();
    await page.locator("#analysisConfirmCancelButton").click();
    await idle(page);
    await page.locator("#fileList .file-item button").first().click();
    await page.waitForFunction(() => !state.images.length, null, { timeout: 15000 });
    await idle(page);
  };
  const leaving = (page) => page.evaluate(() => ({ view: state.activeAppView, quote: state.quoteSessionId || "",
    title: String(elements.knownDetails?.value || "").trim(), stored: Object.keys(localStorage).some((key) => key.startsWith("swooshz_quote_session_v2:")) }));
  const onServer = async (page, id) => (await page.request.get(`${run.server.baseUrl}/api/quote-sessions/${id}`)).status() === 200;
  const PATTERN = "**/api/quote-sessions/*";
  // What the dialog says and the reference the page logged for the answer it could not read.
  const dialogText = (page) => page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingModal.innerText.trim()));
  // The server deletes the quote, and its answer is cut on the way back: the page cannot tell it was deleted.
  const deletedReplyCut = async (route) => {
    const real = await route.fetch();
    return route.fulfill({ status: 200, contentType: "application/json", body: (await real.text()).slice(0, 8) });
  };
  for (const [name, answer] of Object.entries({ ...BAD_ANSWERS, deletedReplyCut })) {
    await scenarioStep(`backKeepsTheUnfinishedQuote:${name}`, () => withPage(async (page) => {
      await unfinishedQuote(page);
      const before = await leaving(page);
      const logged = [];
      page.on("request", (request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname === "/api/log") logged.push(request.postDataJSON()?.details?.error_reference);
      });
      let answered = 0;
      await page.route(PATTERN, (route) => {
        if (route.request().method() !== "DELETE") return route.continue();
        answered += 1;
        return answer(route);
      });
      await leaveAnyway(page);
      await free(page);
      const after = await leaving(page);
      const title = await dialog(page);
      const text = await dialogText(page);
      // Whether it was deleted cannot be told, and the reference is the one in the log.
      const reference = text.match(/Reference: (ERR-[0-9A-F]+)\./)?.[1] || "";
      const told = /This quote could not be confirmed as deleted\./.test(text) && !/was not deleted/.test(text)
        && Boolean(reference) && logged.includes(reference) && /Code: RESULT_NOT_READY\.$/.test(text.split("\n").find((row) => row.includes("Reference")) || "");
      await page.unroute(PATTERN);
      let gone = false;
      if (after.view === "quote") {
        await page.locator("#excelGeneratingCloseButton").click();
        await leaveAnyway(page);
        await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
        gone = !await onServer(page, before.quote);
      }
      check(`backKeepsTheUnfinishedQuote:${name}`, answered === 1 && after.view === "quote" && after.quote === before.quote && after.stored
        && after.title === before.title && title === "Delete not confirmed" && told && gone, { answered, before, after, title, text, logged, gone });
    }));
  }
  // The app's own "not found" for a quote that is already gone is an answer: Back goes on.
  await scenarioStep("backGoesOnWhenTheQuoteIsAlreadyGone", () => withPage(async (page) => {
    await unfinishedQuote(page);
    const { quote } = await leaving(page);
    const removed = await run.api(page, "DELETE", `/api/quote-sessions/${quote}`);
    await leaveAnyway(page);
    await free(page);
    const after = await leaving(page);
    check("backGoesOnWhenTheQuoteIsAlreadyGone", removed.status === 200 && after.view === "dashboard" && await dialog(page) === "", { removed, after });
  }));
}

async function quoteTemplates() {
  if (only && !only.startsWith("template")) return;
  const page = await templatesRun.signedInPage();
  // What body does while one kind of request gets this answer; returns how many requests got it.
  const answering = async (method, answer, body) => {
    const pattern = /\/api\/settings\/quote-templates/;
    let answered = 0;
    const handler = (route) => {
      if (route.request().method() !== method) return route.fallback();
      answered += 1;
      return answer(route);
    };
    await page.route(pattern, handler);
    try { await body(); } finally { await page.unroute(pattern, handler); }
    return answered;
  };
  const KEPT = "Synthetic kept template";
  const listed = async () => (await (await page.request.get(templatesRun.server.baseUrl + "/api/settings/quote-templates")).json())
    .templates.map((template) => template.name);
  const listReady = async () => {
    await page.evaluate(() => quoteTemplatesSettings.loadList());
    await page.waitForFunction(() => quoteTemplatesSettings.list.status === "ready", null, { timeout: 30000 });
  };
  const editing = () => page.evaluate(() => Boolean(quoteTemplatesSettings.editor));
  const openCopy = async (name) => {
    await listReady();
    await page.getByRole("button", { name: "Make a copy", exact: true }).first().click();
    await page.locator("#qtNameInput").fill(name);
  };
  const keptId = () => page.evaluate((name) => quoteTemplatesSettings.list.templates.find((template) => template.name === name)?.id || "", KEPT);
  const askDelete = async () => {
    await listReady();
    const id = await keptId();
    await page.locator(`#qtMore-${id}`).click();
    await page.locator(`#qtMenu-${id}`).getByRole("menuitem", { name: "Delete" }).click();
    await page.locator("#qtDeleteModal").waitFor({ state: "visible" });
  };
  await page.locator("#settingsButton").click();
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtList .qt-row").first().waitFor();

  for (const [name, answer] of Object.entries(BAD_ANSWERS)) {
    await scenarioStep(`templateSaveKeepsTheEdits:${name}`, async () => {
      await openCopy(`Synthetic ${name}`);
      const answered = await answering("POST", answer, async () => {
        await page.locator("#qtSaveButton").click();
        await page.waitForFunction(() => !quoteTemplatesSettings.editor || !document.querySelector("#qtSaveError").hidden, null, { timeout: 30000 });
      });
      const after = await page.evaluate(() => ({ editing: Boolean(quoteTemplatesSettings.editor), name: document.querySelector("#qtNameInput").value,
        error: document.querySelector("#qtSaveErrorText").textContent }));
      // Cancel asks once before it drops the edits.
      for (let press = 0; press < 2 && await editing(); press += 1) await page.locator("#qtCancelButton").click();
      check(`templateSaveKeepsTheEdits:${name}`, answered === 1 && after.editing && after.name === `Synthetic ${name}`
        && after.error.startsWith("Something went wrong. Your changes are still here"), { answered, after });
    });
  }
  // The server saved the template and its answer was lost, or came without the template: the list says it is saved.
  const banner = () => page.locator("#qtListStatus").innerText();
  const inList = async (name) => (await listed()).filter((listedName) => listedName === name).length;
  const pressSave = async () => {
    await page.locator("#qtSaveButton").click();
    await page.waitForFunction(() => !quoteTemplatesSettings.saveBusy && quoteTemplatesSettings.list.status !== "loading", null, { timeout: 30000 });
  };
  for (const [name, answer] of [...Object.entries(DONE_BUT_LOST), ["noTemplate", changed((body) => ({ status: body.status }))]]) {
    await scenarioStep(`templateSavedAnswerLost:${name}`, async () => {
      const label = `Synthetic saved ${name}`;
      await openCopy(label);
      const answered = await answering("POST", answer, pressSave);
      check(`templateSavedAnswerLost:${name}`, answered === 1 && !await editing() && (await banner()).startsWith("Saved.") && await inList(label) === 1,
        { answered, editing: await editing(), banner: await banner(), stored: await inList(label) });
      await listReady();
    });
  }
  // The list is lost too: the page says so, and the next press changes that template instead of adding a second one.
  await scenarioStep("templateSavedAnswerAndListLost", async () => {
    const label = "Synthetic saved unsure";
    await openCopy(label);
    const first = async () => ({ editing: await editing(), said: await page.locator("#qtSaveError").innerText() });
    await answering("GET", proxyPage(502), () => answering("POST", DONE_BUT_LOST.cut200, pressSave));
    const unsure = await first();
    await answering("GET", proxyPage(502), pressSave);
    const stillUnsure = await first();
    await page.locator("#qtNameInput").fill(`${label} renamed`);
    await pressSave();
    check("templateSavedAnswerAndListLost", [unsure, stillUnsure].every((seen) => seen.editing && /^Template may have been saved\..*press Save to check again\./s.test(seen.said))
      && !await editing() && await inList(label) === 0 && await inList(`${label} renamed`) === 1, { unsure, stillUnsure, editing: await editing(), stored: await listed() });
  });
  await scenarioStep("templateSaveWorks", async () => {
    await openCopy(KEPT);
    await page.locator("#qtSaveButton").click();
    await page.waitForFunction(() => !quoteTemplatesSettings.editor && quoteTemplatesSettings.list.status === "ready", null, { timeout: 30000 });
    check("templateSaveWorks", (await listed()).includes(KEPT), await listed());
  });
  for (const [name, answer] of Object.entries(BAD_ANSWERS)) {
    await scenarioStep(`templateDefaultNotTaken:${name}`, async () => {
      await listReady();
      const id = await keptId();
      const answered = await answering("POST", answer, () => page.evaluate((templateId) => quoteTemplatesSettings.setDefault(templateId), id));
      const text = await page.locator("#qtListStatus").innerText();
      check(`templateDefaultNotTaken:${name}`, answered === 1 && text.startsWith("Not changed."), { answered, text });
    });
  }
  // The server changed the default and its answer was lost, or the app answered with its own failure: the list says what is true.
  const makeDefault = async (answer, id) => {
    const answered = await answering("POST", answer, () => page.evaluate((templateId) => quoteTemplatesSettings.setDefault(templateId), id));
    return { answered, text: await banner(), focused: await page.evaluate((templateId) => document.activeElement.id === `qtMore-${templateId}`, id) };
  };
  const failedAfterAll = async (route) => { await route.fetch(); return json(503, { status: "failed", error: "Synthetic failure", error_reference: "ERR-0000ABCD" })(route); };
  for (const [name, answer] of Object.entries({ ...DONE_BUT_LOST, appFailure: failedAfterAll })) {
    await scenarioStep(`templateDefaultAnswerLost:${name}`, async () => {
      await page.evaluate(() => quoteTemplatesSettings.setDefault("standard"));
      await listReady();
      const seen = await makeDefault(answer, await keptId());
      check(`templateDefaultAnswerLost:${name}`, seen.answered === 1 && seen.focused && seen.text.startsWith("Default changed.") && seen.text.includes(`"${KEPT}" is now the workspace default.`), seen);
    });
  }
  await scenarioStep("templateDefaultAnswerAndListLost", async () => {
    await page.evaluate(() => quoteTemplatesSettings.setDefault("standard"));
    await listReady();
    const id = await keptId();
    let seen;
    await answering("GET", proxyPage(502), async () => { seen = await makeDefault(DONE_BUT_LOST.cut200, id); });
    check("templateDefaultAnswerAndListLost", seen.answered === 1 && /^May have been saved\.\s*The list could not be read to check\./.test(seen.text), seen);
    await page.evaluate(() => quoteTemplatesSettings.setDefault("standard"));
  });
  for (const [name, answer] of Object.entries(BAD_ANSWERS)) {
    await scenarioStep(`templateDeleteNotTaken:${name}`, async () => {
      await askDelete();
      const answered = await answering("DELETE", answer, async () => {
        await page.locator("#qtDeleteConfirm").click();
        await page.waitForFunction(() => document.querySelector("#qtDeleteModal").hidden || !document.querySelector("#qtDeleteError").hidden, null, { timeout: 30000 });
      });
      const after = await page.evaluate(() => ({ open: !document.querySelector("#qtDeleteModal").hidden,
        error: document.querySelector("#qtDeleteError").textContent.trim(), canRetry: !document.querySelector("#qtDeleteConfirm").disabled }));
      if (after.open) await page.locator("#qtDeleteCancel").click();
      check(`templateDeleteNotTaken:${name}`, answered === 1 && after.open && after.canRetry && after.error.startsWith("Something went wrong.")
        && (await listed()).includes(KEPT), { answered, after });
    });
  }
  await scenarioStep("templateDeleteWorks", async () => {
    await askDelete();
    await page.locator("#qtDeleteConfirm").click();
    await page.waitForFunction(() => document.querySelector("#qtDeleteModal").hidden, null, { timeout: 30000 });
    check("templateDeleteWorks", !(await listed()).includes(KEPT), await listed());
  });
}

// Company profiles and pricing references: a save, delete or template tag counts only on the app's whole answer.
async function settingsSaves() {
  if (only && !only.startsWith("profile") && !only.startsWith("reference")) return;
  await templatesRun.seedDatabase();
  const page = await templatesRun.signedInPage({ address: "198.51.100.200" });
  const REFERENCES = "/api/settings/pricing-references";
  const stored = async () => {
    const read = async (route) => (await page.request.get(templatesRun.server.baseUrl + route)).json();
    return { profiles: (await read("/api/profiles")).company_profiles.map((profile) => profile.label), references: (await read(REFERENCES)).pricing_references };
  };
  // The bad answers this request gets, one press each, then the app's own answer. `start` brings the page to where it
  // can be pressed, unless the case before left it there; `show` is what staff see after a press.
  const eachAnswer = async (name, { method, pattern, extra, start = async () => {}, press, show, kept, works }) => {
    for (const [answerName, answer] of Object.entries({ ...BAD_ANSWERS, ...extra })) {
      await scenarioStep(`${name}NotTaken:${answerName}`, async () => {
        await start();
        let answered = 0;
        const bad = (route) => (route.request().method() === method ? (answered += 1, answer(route)) : route.fallback());
        await page.route(pattern, bad);
        try { await press(); } finally { await page.unroute(pattern, bad); }
        const shown = await show();
        check(`${name}NotTaken:${answerName}`, answered === 1 && kept(shown), { answered, shown });
      });
    }
    await scenarioStep(`${name}Works`, async () => {
      await start();
      await press();
      check(`${name}Works`, works(await stored(), await show()), { stored: (await stored()).profiles, shown: await show() });
    });
  };

  // Company profiles, on a new quote's Quote Company step.
  const PROFILES = "**/api/settings/profiles";
  const status = () => page.locator("#presetStatus").innerText();
  const named = async (name) => (await stored()).profiles.filter((label) => label === name).length;
  const listed = () => page.locator("#presetSelect option").allTextContents();
  const shows = async (name) => (await listed()).filter((text) => text.includes(name)).length;
  // Requests of one method on one address get this answer while body runs; returns how many did.
  const answering = async (pattern, method, answer, body) => {
    let answered = 0;
    const handler = (route) => (route.request().method() === method ? (answered += 1, answer(route)) : route.fallback());
    await page.route(pattern, handler);
    try { await body(); } finally { await page.unroute(pattern, handler); }
    return answered;
  };
  const pressSave = async () => {
    await page.locator("#confirmProfileNameButton").click();
    await page.waitForFunction(() => !state.profileSaveBusy, null, { timeout: 30000 });
  };
  // Each step starts with no dialog or save in doubt left by the one before, and the profiles as the server has them.
  const fresh = () => page.evaluate(async () => {
    state.profileSaveUnconfirmed = null;
    hideProfileOverwriteModal({ force: true });
    hideProfileNameModal({ force: true });
    hideProfileDeleteModal({ force: true });
    await loadProfiles();
  });
  const askSave = async (name) => {
    await fresh();
    await page.locator("#savePresetButton").click();
    await page.locator("#profileNameInput").fill(name);
  };
  const saveForm = async () => ({ open: await page.locator("#profileNameModal").isVisible(), error: await page.locator("#profileNameError").textContent(), status: await status() });
  // The profile a case saves over or deletes, made here when the case that saves it was not run.
  const have = async (label) => {
    if (await named(label)) return;
    const made = await templatesRun.api(page, "POST", "/api/settings/profiles", { operation: "create", id: label.toLowerCase().replace(/[^a-z0-9]+/g, "-"), label, defaults: { company: { name: "Another synthetic company" } } });
    if (made.status !== 200) throw new Error("profile not made: " + JSON.stringify(made).slice(0, 300));
  };
  const pressDelete = async () => {
    await page.locator("#confirmProfileDeleteButton").click();
    await page.waitForFunction(() => !state.profileDeleteBusy, null, { timeout: 30000 });
  };
  const askDelete = async (name) => {
    await have(name);
    await fresh();
    await page.evaluate((label) => { state.selectedPresetValue = companyProfileOptionValue(state.companyProfiles.find((profile) => profile.label === label).id); renderPresetOptions(); updatePresetButtons(); }, name);
    await page.locator("#profileActionsMenuButton").click();
    await page.locator("#deletePresetButton").click();
    await page.locator("#profileDeleteModal").waitFor({ state: "visible" });
  };
  const deleteForm = async () => ({ open: await page.locator("#profileDeleteModal").isVisible(), error: await page.locator("#profileDeleteError").textContent(), status: await status() });

  // The server saved or deleted the profile and its answer was lost (#209): the page reads the profile list and goes by it,
  // so a repeat never makes a second profile and a delete that worked never reads Failed.
  const profilesDoneButLost = async () => {
    const MAY_BE_SAVED = /^The profile may have been saved, .+ Press Save to check again\./;
    const MAY_BE_DELETED = /^The profile may have been deleted, .+ Press Delete to check again\./;
    for (const [name, answer] of Object.entries(DONE_BUT_LOST)) {
      const profile = `Synthetic lost ${name}`;
      await scenarioStep(`profileSavedAnswerLost:${name}`, async () => {
        await askSave(profile);
        const posts = await answering(PROFILES, "POST", answer, pressSave);
        const first = await saveForm();
        if (first.open) await pressSave();
        check(`profileSavedAnswerLost:${name}`, posts === 1 && !first.open && first.status.startsWith(`Saved "${profile}".`) && await named(profile) === 1
          && await shows(profile) === 1, { posts, first, stored: await named(profile) });
      });
      await scenarioStep(`profileDeletedAnswerLost:${name}`, async () => {
        await askDelete(profile);
        await answering(`${PROFILES}/*`, "DELETE", answer, pressDelete);
        const after = await deleteForm();
        check(`profileDeletedAnswerLost:${name}`, !after.open && after.status.startsWith(`Deleted "${profile}".`) && await named(profile) === 0 && await shows(profile) === 0, after);
      });
    }
    // The list cannot be read either: the page says so, a press only reads the list again, and nothing is sent twice.
    const LIST = [PROFILES, "GET", proxyPage(502)];
    const UNSURE = "Synthetic unsure profile";
    await scenarioStep("profileSavedAnswerAndListLost", async () => {
      await askSave(UNSURE);
      let posts = 0;
      const count = (request) => { if (request.method() === "POST" && new URL(request.url()).pathname === "/api/settings/profiles") posts += 1; };
      page.on("request", count);
      const said = [];
      for (const list of [proxyPage(502), json(200, {})]) {
        await answering(PROFILES, "GET", list, () => answering(PROFILES, "POST", DONE_BUT_LOST.cut200, pressSave));
        said.push(await saveForm());
      }
      await pressSave();
      page.off("request", count);
      const after = await saveForm();
      check("profileSavedAnswerAndListLost", said.every((form) => form.open && MAY_BE_SAVED.test(form.error) && / Code: [A-Z_]+\.$/.test(form.error)) && posts === 1
        && !after.open && after.status.startsWith(`Saved "${UNSURE}".`) && await named(UNSURE) === 1, { said, posts, after, stored: await named(UNSURE) });
    });
    const pressOverwrite = async () => {
      await page.locator("#confirmProfileNameButton").click();
      await page.locator("#confirmProfileOverwriteButton").click();
      await page.waitForFunction(() => !state.profileSaveBusy, null, { timeout: 30000 });
    };
    // Saving over a profile: its new revision shows the save was done.
    await scenarioStep("profileOverwrittenAnswerLost", async () => {
      const revision = async () => (await (await page.request.get(templatesRun.server.baseUrl + "/api/profiles")).json()).company_profiles.find((profile) => profile.label === UNSURE)?.revision;
      await have(UNSURE);
      const before = await revision();
      await askSave(UNSURE);
      await answering(PROFILES, "POST", DONE_BUT_LOST.cut200, pressOverwrite);
      const after = await saveForm();
      check("profileOverwrittenAnswerLost", !after.open && after.status.startsWith(`Saved "${UNSURE}".`) && await revision() === before + 1 && await named(UNSURE) === 1, { before, after });
    });
    // Counts the saves the page sends while body runs, whoever answers them.
    const sends = async (body) => {
      let posts = 0;
      const count = (request) => { if (request.method() === "POST" && new URL(request.url()).pathname === "/api/settings/profiles") posts += 1; };
      page.on("request", count);
      try { await body(); } finally { page.off("request", count); }
      return posts;
    };
    // "May have been saved", and it was not: one press saves it once, and the page behind is done with it.
    const onePressSaves = async (name, label, press) => {
      await scenarioStep(name, async () => {
        const before = await storedRevision(label) ?? 0;
        await askSave(label);
        await answering(...LIST, () => answering(PROFILES, "POST", proxyPage(502), press));
        const first = await saveForm();
        const posts = await sends(pressSave);
        await page.waitForTimeout(300);
        const after = await saveForm();
        const asked = await page.locator("#profileOverwriteModal").isVisible();
        check(name, first.open && MAY_BE_SAVED.test(first.error) && posts === 1 && !after.open && !asked && after.status.startsWith(`Saved "${label}".`)
          && await named(label) === 1 && await storedRevision(label) === before + 1, { first, posts, after, asked, stored: await named(label) });
      });
    };
    const storedRevision = async (label) => (await (await page.request.get(templatesRun.server.baseUrl + "/api/profiles")).json()).company_profiles.find((profile) => profile.label === label)?.revision;
    await onePressSaves("profileNotSavedThenOnePress", "Synthetic one press", pressSave);
    if ("profileNotOverwrittenThenOnePress".includes(only)) await have(UNSURE);
    await onePressSaves("profileNotOverwrittenThenOnePress", UNSURE, pressOverwrite);
    // The connection drops while the server is still saving: the list does not show the profile yet. Whichever of the
    // two sends the server finishes first, it makes one profile.
    const heldSave = () => {
      const held = {};
      held.hold = async (route) => { held.request = { headers: await route.request().allHeaders(), data: route.request().postData() }; return route.abort("connectionreset"); };
      held.finish = async () => {
        const answer = await page.request.post(templatesRun.server.baseUrl + "/api/settings/profiles", held.request);
        held.status = answer.status();
      };
      return held;
    };
    for (const [name, order] of [["firstSendDoneFirst", "before"], ["firstSendDoneLast", "after"]]) {
      await scenarioStep(`profileStillSaving:${name}`, async () => {
        const label = `Synthetic still saving ${order}`;
        const first = heldSave();
        await askSave(label);
        await answering(PROFILES, "POST", first.hold, pressSave);
        const unsure = await saveForm();
        if (order === "before") await answering(PROFILES, "POST", async (route) => { await first.finish(); return route.continue(); }, pressSave);
        else { await pressSave(); await first.finish(); }
        const after = await saveForm();
        check(`profileStillSaving:${name}`, unsure.open && first.status === 200 && !after.open && after.status.startsWith(`Saved "${label}".`)
          && await named(label) === 1 && await shows(label) === 1, { unsure, first: first.status, after, stored: await named(label) });
      });
    }
    // Saving over a profile while its first send is still on its way: whichever is done first, it was saved as sent.
    for (const [name, order] of [["firstSendDoneFirst", "before"], ["firstSendDoneLast", "after"]]) {
      await scenarioStep(`profileStillReplacing:${name}`, async () => {
        const first = heldSave();
        await have(UNSURE);
        const revision = await storedRevision(UNSURE);
        await askSave(UNSURE);
        await answering(PROFILES, "POST", first.hold, pressOverwrite);
        const unsure = await saveForm();
        if (order === "before") await answering(PROFILES, "POST", async (route) => { await first.finish(); return route.continue(); }, pressSave);
        else { await pressSave(); await first.finish(); }
        const after = await saveForm();
        check(`profileStillReplacing:${name}`, unsure.open && first.status === 200 && !after.open && after.status.startsWith(`Saved "${UNSURE}".`)
          && await storedRevision(UNSURE) === revision + 1 && await named(UNSURE) === 1, { unsure, first: first.status, after, revision, now: await storedRevision(UNSURE) });
      });
    }
    // The same, but staff changed the details before the second press: still one profile, and Save asks before it replaces it.
    await scenarioStep("profileStillSaving:detailsChanged", async () => {
      const label = "Synthetic still saving changed";
      const first = heldSave();
      await askSave(label);
      await answering(PROFILES, "POST", first.hold, pressSave);
      await page.locator("#cancelProfileNameButton").click();
      await page.locator("#quoteCompanyNameEditor").fill("Synthetic changed company");
      await page.locator("#savePresetButton").click();
      await page.locator("#profileNameInput").fill(label);
      await answering(PROFILES, "POST", async (route) => { await first.finish(); return route.continue(); }, pressSave);
      const refused = await saveForm();
      await page.locator("#confirmProfileNameButton").click();
      await page.waitForFunction(() => !state.profileSaveBusy, null, { timeout: 30000 });
      const asked = await page.locator("#profileOverwriteModal").isVisible();
      check("profileStillSaving:detailsChanged", first.status === 200 && refused.open && /^A company profile with this name already exists\. .*press Save again to replace it if it is yours\. .*Code: STATE_CONFLICT\.$/.test(refused.error) && asked && await named(label) === 1,
        { first: first.status, refused, asked, stored: await named(label) });
    });
    // A listed profile is this save only when this save made or changed it. Both were there before, as they were sent.
    await scenarioStep("profileNotThisSave:unchangedRevision", async () => {
      const label = "Synthetic saved as it is";
      await askSave(label);
      await pressSave();
      const before = await storedRevision(label);
      await askSave(label);
      await answering(PROFILES, "POST", json(200, {}), pressOverwrite);
      const first = await saveForm();
      check("profileNotThisSave:unchangedRevision", first.open && first.error.startsWith("Failed.") && await storedRevision(label) === before, { before, after: await storedRevision(label), first });
    });
    await scenarioStep("profileNotThisSave:knownBefore", async () => {
      // A shared profile of the same name and details, as a staff member who may not change it sees it.
      const label = "Synthetic shared name";
      await askSave(label);
      await pressSave();
      const shared = changed((answer) => ({ ...answer, company_profiles: answer.company_profiles.map((profile) => (
        profile.label === label ? { ...profile, permissions: { ...profile.permissions, canUpdate: false } } : profile)) }));
      let first;
      await answering("**/api/profiles", "GET", shared, () => answering(PROFILES, "GET", shared, async () => {
        await askSave(label);
        await answering(PROFILES, "POST", json(200, {}), pressSave);
        first = await saveForm();
      }));
      check("profileNotThisSave:knownBefore", first.open && first.error.startsWith("Failed.") && await named(label) === 1, { first, stored: await named(label) });
    });
    await scenarioStep("profileDeletedAnswerAndListLost", async () => {
      await askDelete(UNSURE);
      await answering(...LIST, () => answering(`${PROFILES}/*`, "DELETE", DONE_BUT_LOST.cut200, pressDelete));
      const first = await deleteForm();
      await pressDelete();
      const after = await deleteForm();
      check("profileDeletedAnswerAndListLost", first.open && MAY_BE_DELETED.test(first.error) && !after.open && /was not found\. Code: NOT_FOUND\.$/.test(after.status)
        && await shows(UNSURE) === 0, { first, after });
    });
    // Someone else's profile of the same name is not this save: the page does not say Saved, and Save asks before it replaces it.
    const SAME = "Synthetic same name";
    await scenarioStep("profileOfTheSameNameIsNotThisSave", async () => {
      await askSave(SAME);
      const other = await templatesRun.api(page, "POST", "/api/settings/profiles", { operation: "create", id: "synthetic-same", label: SAME, defaults: { company: { name: "Another synthetic company" } } });
      await answering(PROFILES, "POST", proxyPage(502), pressSave);
      const first = await saveForm();
      await page.locator("#confirmProfileNameButton").click();
      await page.waitForFunction(() => !state.profileSaveBusy, null, { timeout: 30000 });
      const asked = await page.locator("#profileOverwriteModal").isVisible();
      check("profileOfTheSameNameIsNotThisSave", other.status === 200 && first.open && first.error.startsWith("Failed.") && asked && await named(SAME) === 1, { other: other.status, first, asked });
    });
    // Deleted in another window meanwhile: the page says it was not found and stops listing it.
    await scenarioStep("profileAlreadyGone", async () => {
      await askDelete(SAME);
      const { id, revision } = await page.evaluate((label) => state.companyProfiles.find((profile) => profile.label === label), SAME);
      const removed = await templatesRun.api(page, "DELETE", `/api/settings/profiles/${id}?revision=${revision}`);
      await pressDelete();
      const after = await deleteForm();
      check("profileAlreadyGone", removed.status === 200 && !after.open && after.status === `"${SAME}" was not found. Code: NOT_FOUND.` && await shows(SAME) === 0, { removed, after });
    });
  };

  const profiles = async () => {
    const PROFILE = "Synthetic new profile";
    await templatesRun.buildToBasis(page);
    await templatesRun.tickOpenLines(page);
    await templatesRun.confirm(page, { goOn: false });
    await templatesRun.finishDetails(page, { toOutput: false });
    await eachAnswer("profileSave", {
      start: async () => { if (!await page.locator("#profileNameModal").isVisible()) await askSave(PROFILE); },
      method: "POST", pattern: "**/api/settings/profiles", extra: { noProfile: json(200, { status: "saved" }), profileWithoutId: json(200, { status: "saved", profile: { label: PROFILE } }) },
      press: async () => {
        await page.locator("#confirmProfileNameButton").click();
        await page.waitForFunction(() => !state.profileSaveBusy, null, { timeout: 30000 });
      },
      show: async () => ({ open: await page.locator("#profileNameModal").isVisible(), name: await page.locator("#profileNameInput").inputValue(),
        error: await page.locator("#profileNameError").textContent(), listed: (await listed()).some((text) => text.includes(PROFILE)) }),
      kept: (shown) => shown.open && shown.name === PROFILE && shown.error.startsWith("Failed.") && !shown.listed,
      works: (saved, shown) => saved.profiles.includes(PROFILE) && shown.listed && !shown.open,
    });
    await eachAnswer("profileDelete", {
      start: async () => { if (!await page.locator("#profileDeleteModal").isVisible()) await askDelete(PROFILE); },
      method: "DELETE", pattern: "**/api/settings/profiles/*", extra: {},
      press: async () => {
        await page.locator("#confirmProfileDeleteButton").click();
        await page.waitForFunction(() => !state.profileDeleteBusy, null, { timeout: 30000 });
      },
      show: async () => ({ open: await page.locator("#profileDeleteModal").isVisible(), error: await page.locator("#profileDeleteError").textContent(),
        listed: (await listed()).some((text) => text.includes(PROFILE)) }),
      kept: (shown) => shown.open && shown.error.startsWith("Failed.") && shown.listed,
      works: (saved, shown) => !saved.profiles.includes(PROFILE) && !shown.listed && !shown.open,
    });
    await profilesDoneButLost();
  };

  // Pricing references, in Settings > Pricing Reference > Manage.
  const pricingReferences = async () => {
    await page.locator("#settingsButton").click();
    await page.locator("#settingsPricingTab").click();
    await page.locator("#pricingReferenceManageTab").click();
    await page.waitForFunction(() => pricingReferenceTemplateTag.loaded, null, { timeout: 30000 });
    await page.locator("#deletePricingReferenceSelect").selectOption("company::synthetic-reference");
    await page.locator("#pricingReferenceManageStatus [data-pricing-reference-table-open]").waitFor({ state: "visible", timeout: 30000 });
    const ours = ({ references }) => references.find((reference) => reference.id === "synthetic-reference");
    const tagSelect = page.locator("#pricingReferenceTemplateSelect");
    const status = page.locator("#pricingReferenceManageStatus");
    await eachAnswer("referenceTag", {
      method: "POST", pattern: "**/quote-template", extra: { noTag: json(200, { status: "saved" }),
        otherTag: json(200, { status: "saved", pricing_reference_id: "synthetic-reference", quote_template_id: "default" }) },
      press: async () => {
        await tagSelect.selectOption("standard");
        await page.waitForFunction(() => !pricingReferenceTemplateTag.busy && pricingReferenceTemplateTag.notice, null, { timeout: 30000 });
      },
      show: async () => ({ tag: await tagSelect.inputValue(), status: await status.innerText() }),
      kept: (shown) => shown.tag === "default" && shown.status.includes("The quote template was not saved."),
      works: (saved, shown) => ours(saved)?.quote_template_id === "standard" && shown.tag === "standard" && shown.status.includes("now use Standard."),
    });
    await status.locator("[data-pricing-reference-table-open]").click();
    await page.locator("#pricingReferenceTableBody [data-preview-field='description']").first().fill("sqm synthetic carpet tile edited");
    await page.locator("#pricingReferenceTableCloseButton").click();
    await eachAnswer("referenceSave", {
      method: "POST", pattern: `**${REFERENCES}`, extra: { noReference: json(200, { status: "saved" }) },
      press: async () => {
        await page.locator("#pricingReferenceSaveButton").click();
        await page.waitForFunction(() => !state.pricingReferenceSaveBusy, null, { timeout: 30000 });
      },
      show: async () => ({ status: await status.innerText(), edit: await page.evaluate(() => state.pendingPricingReference?.items?.[0]?.description || ""),
        canSave: await page.locator("#pricingReferenceSaveButton").isEnabled() }),
      kept: (shown) => /Failed\.\s/.test(shown.status) && !shown.status.includes("Saved successfully") && shown.edit.endsWith("edited") && shown.canSave,
      works: (saved, shown) => shown.status.includes("Saved successfully.") && shown.edit.endsWith("edited"),
    });
    await page.locator("#deletePricingReferenceButton").click();
    await page.locator("#confirmPricingReferenceDeleteButton").waitFor({ state: "visible" });
    await eachAnswer("referenceDelete", {
      method: "DELETE", pattern: `**${REFERENCES}/*`, extra: { noList: json(200, { status: "deleted" }), listOnly: json(200, { pricing_references: [] }) },
      press: async () => {
        await page.locator("#confirmPricingReferenceDeleteButton").click();
        await page.waitForFunction(() => !state.pricingReferenceDeleteBusy, null, { timeout: 30000 });
      },
      show: async () => ({ asking: await page.locator("#confirmPricingReferenceDeleteButton").isVisible(), error: await page.locator("#pricingReferenceDeleteError").textContent(),
        listed: await page.locator('#deletePricingReferenceSelect option[value="company::synthetic-reference"]').count() }),
      kept: (shown) => shown.asking && shown.error.startsWith("Failed.") && shown.listed === 1,
      works: (saved, shown) => !ours(saved) && shown.listed === 0,
    });
    // The server deleted it and the answer was lost, or it was already gone: neither reads Failed.
    const option = (id) => page.locator(`#deletePricingReferenceSelect option[value="company::${id}"]`).count();
    const copies = [...Object.keys(DONE_BUT_LOST), "listLostToo", "alreadyGone"];
    const { items } = JSON.parse(await fs.readFile(path.join(templatesRun.dirs.pricing, "synthetic-exhibition-fixture-pricing", "pricing-catalog.json"), "utf8"));
    for (const name of copies) {
      const made = await templatesRun.api(page, "POST", REFERENCES, { id: `synthetic-${name.toLowerCase()}`, label: `Synthetic ${name}`, tax: { label: "GST", rate: 0.09 }, currency: "SGD", items: items.slice(0, 1) });
      if (made.status !== 200) throw new Error("reference not made: " + JSON.stringify(made).slice(0, 300));
    }
    await page.evaluate(async () => { await loadProfiles(); renderPricingReferenceDeleteOptions(); });
    const asked = async (id, body) => {
      if (await page.locator("#confirmPricingReferenceDeleteButton").isVisible()) await page.locator("#cancelPricingReferenceDeleteButton").click();
      await page.locator("#deletePricingReferenceSelect").selectOption(`company::${id}`);
      await page.locator("#deletePricingReferenceButton").click();
      await page.locator("#confirmPricingReferenceDeleteButton").waitFor({ state: "visible" });
      await body();
      return { asking: await page.locator("#confirmPricingReferenceDeleteButton").isVisible(), error: await page.locator("#pricingReferenceDeleteError").textContent(), listed: await option(id) };
    };
    const press = async () => {
      await page.locator("#confirmPricingReferenceDeleteButton").click();
      await page.waitForFunction(() => !state.pricingReferenceDeleteBusy, null, { timeout: 30000 });
    };
    const gone = (shown) => !shown.asking && shown.listed === 0;
    for (const [name, answer] of Object.entries(DONE_BUT_LOST)) {
      await scenarioStep(`referenceDeletedAnswerLost:${name}`, async () => {
        const shown = await asked(`synthetic-${name}`, () => answering(`**${REFERENCES}/*`, "DELETE", answer, press));
        check(`referenceDeletedAnswerLost:${name}`, gone(shown), shown);
      });
    }
    await scenarioStep("referenceDeletedAnswerAndListLost", async () => {
      const first = await asked("synthetic-listlosttoo", () => answering("**/api/profiles", "GET", proxyPage(502), () => answering(`**${REFERENCES}/*`, "DELETE", DONE_BUT_LOST.cut200, press)));
      await press();
      const after = { asking: await page.locator("#confirmPricingReferenceDeleteButton").isVisible(), listed: await option("synthetic-listlosttoo") };
      check("referenceDeletedAnswerAndListLost", first.asking && /^The pricing reference may have been deleted, .+ Press Delete to check again\./.test(first.error) && gone(after), { first, after });
    });
    await scenarioStep("referenceAlreadyGone", async () => {
      const shown = await asked("synthetic-alreadygone", async () => {
        const { body } = await templatesRun.api(page, "GET", `${REFERENCES}/synthetic-alreadygone?source=company`);
        const removed = await templatesRun.api(page, "DELETE", `${REFERENCES}/synthetic-alreadygone?source=company&save_revision=${encodeURIComponent(body.save_revision)}`);
        if (removed.status !== 200) throw new Error("reference not deleted: " + JSON.stringify(removed).slice(0, 300));
        await press();
      });
      check("referenceAlreadyGone", gone(shown), shown);
    });
  };
  // A new pricing reference, imported from a file. The mock AI answers the import.
  const newPricingReferences = async () => {
    const LIST = ["**/api/profiles", "GET", proxyPage(502)];
    const status = page.locator("#pricingReferenceManageStatus");
    const held = async (name) => (await stored()).references.filter((reference) => reference.label === name).length;
    const press = async () => {
      await page.locator("#pricingReferenceSaveButton").click();
      await page.waitForFunction(() => !state.pricingReferenceSaveBusy, null, { timeout: 30000 });
    };
    const shown = async () => `${await status.innerText()} ${await page.locator("#pricingReferencePreview").innerText()}`.replace(/\s+/g, " ");
    const importAs = async (name) => {
      await page.locator("#pricingReferenceImportTab").click();
      await page.locator("#pricingReferenceFile").setInputFiles([]);
      await page.locator("#pricingReferenceFile").setInputFiles({ name: "synthetic-new.csv", mimeType: "text/csv", buffer: Buffer.from(NEW_REFERENCE_CSV) });
      await page.locator("#pricingReferenceName").waitFor({ state: "visible", timeout: 60000 });
      await page.locator("#pricingReferenceName").fill(name);
    };
    const saysSaved = (text) => text.includes("Saved successfully.") && !text.includes("Failed.");
    for (const [name, answer] of Object.entries(DONE_BUT_LOST)) {
      await scenarioStep(`referenceNewSavedAnswerLost:${name}`, async () => {
        const label = `Synthetic import ${name}`;
        await importAs(label);
        await answering(`**${REFERENCES}`, "POST", (route) => (route.request().postDataJSON().label === label && !answer.used ? (answer.used = true, answer(route)) : route.continue()), press);
        const after = await shown();
        check(`referenceNewSavedAnswerLost:${name}`, saysSaved(after) && await held(label) === 1, { after, stored: await held(label) });
      });
    }
    // The list is lost too: a press asks the server again, and no name makes a second one, also one without a Latin letter.
    for (const [name, label] of [["latinName", "Synthetic import twice"], ["otherScript", "\u5408\u6210\u76ee\u5f55"]]) {
      await scenarioStep(`referenceNewNeverTwice:${name}`, async () => {
        await importAs(label);
        await answering(...LIST, () => answering(`**${REFERENCES}`, "POST", DONE_BUT_LOST.cut200, press));
        const first = await shown();
        await press();
        const after = await shown();
        check(`referenceNewNeverTwice:${name}`, /The pricing reference may have been saved, .+ Press Save to check again\./.test(first) && !first.includes("Failed.") && !after.includes("Failed.")
          && await held(label) === 1, { first, after, stored: await held(label) });
      });
    }
    // Not saved at all: it reads Failed, and the next press saves it.
    await scenarioStep("referenceNewNotSaved", async () => {
      const label = "Synthetic import not saved";
      await importAs(label);
      await answering(`**${REFERENCES}`, "POST", proxyPage(502), press);
      const first = await shown();
      await press();
      const after = await shown();
      check("referenceNewNotSaved", first.includes("Failed.") && saysSaved(after) && await held(label) === 1, { first, after, stored: await held(label) });
    });
    // An edit the server saved, and one it did not.
    for (const [name, answer, says] of [["editSaved", DONE_BUT_LOST.cut200, saysSaved], ["editNotSaved", proxyPage(502), (text) => text.includes("Failed.") && !text.includes("Saved successfully.")]]) {
      await scenarioStep(`referenceEditAnswerLost:${name}`, async () => {
        await status.locator("[data-pricing-reference-table-open]").click();
        await page.locator("#pricingReferenceTableBody [data-preview-field='internal_cost']").first().fill(name === "editSaved" ? "81.5" : "82.5");
        await page.locator("#pricingReferenceTableCloseButton").click();
        let posts = 0;
        await answering(`**${REFERENCES}`, "POST", (route) => (posts += 1, posts === 1 ? answer(route) : route.continue()), press);
        const after = await shown();
        check(`referenceEditAnswerLost:${name}`, says(after), { posts, after });
      });
    }
  };
  if (!only || only.startsWith("profile")) await profiles();
  if (!only) {
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  }
  if (!only || only.startsWith("reference")) {
    await pricingReferences();
    await newPricingReferences();
  }
  await page.context().close();
}

// A quote asks its questions, and its pricing reference is then deleted in Settings: the answers cannot be sent yet. The
// page says why and the questions stay on screen with their answers, and nothing is started (#209).
async function questionsStayWithADetailMissing() {
  const name = "answersWithADetailMissingKeepTheQuestions";
  if (!name.includes(only)) return;
  if (only) await templatesRun.seedDatabase(); // the full run has it seeded by now
  const page = await templatesRun.signedInPage({ address: "198.51.100.250" });
  await scenarioStep(name, async () => {
    await new AnalysisCases(templatesRun).askQuestions(page);
    await page.locator("#settingsButton").click();
    await page.locator("#settingsPricingTab").click();
    await page.locator("#pricingReferenceManageTab").click();
    await page.locator("#deletePricingReferenceSelect").selectOption(await page.evaluate(() => pricingReferenceSelectValue(currentPricingReference())));
    await page.locator("#deletePricingReferenceButton").click();
    await page.locator("#confirmPricingReferenceDeleteButton").click();
    await page.waitForFunction(() => !state.pricingReferenceDeleteBusy && !currentPricingReference(), null, { timeout: 30000 });
    await page.locator("#pricingReferenceCloseButton").click();
    let starts = 0;
    page.on("request", (request) => { starts += request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs" ? 1 : 0; });
    const question = page.locator("#basisReviewSurface [data-clarification-index]").first();
    await question.fill("1 metre");
    await page.locator("#basisReviewSurface button[type=submit]").click();
    await settled(page);
    const seen = { ...await card(page), onScreen: await question.isVisible(), answer: await question.inputValue({ timeout: 2000 }).catch(() => ""), ...await outcome(page) };
    check(name, seen.onScreen && seen.answer === "1 metre" && /Code: PRICING_REFERENCE_UNAVAILABLE\.$/.test(seen.popup) && starts === 0, { seen, starts });
  });
  await page.context().close();
}

try {
  await run.start(scenario);
  await confirmPricing();
  await backFromAnUnfinishedQuote();
  await templatesRun.start(scenario, { storage: "sqlite" });
  await quoteTemplates();
  await settingsSaves();
  await questionsStayWithADetailMissing();
  templatesRun.server.boundary.assertClean();
  result.failed = failed;
  if (failed.length) throw new Error("bad answer checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
  await templatesRun.close();
}
