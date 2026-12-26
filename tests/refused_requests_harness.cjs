// What staff read and keep when the server refuses what they pressed (#250): the whole page script, with a stand-in screen and
// a scripted server. Synthetic data only. Usage: node tests/refused_requests_harness.cjs <case>, its refusals as JSON on stdin.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const SOURCE = fs.readFileSync("webapp/static/app.js", "utf8").replace(/\nboot\(\);\s*$/, "\n");
const refusals = JSON.parse(fs.readFileSync(0, "utf8") || "{}");
const VERSION = "1".repeat(64);

// A page of its own for each case; `answer(url, body)` stands for the server.
function openPage(answer) {
  const noop = () => {};
  const element = () => new Proxy({ value: "", textContent: "", innerHTML: "", hidden: true, disabled: false, dataset: {}, style: {}, options: [], children: [], files: [],
    classList: { add: noop, remove: noop, toggle: noop, contains: () => false } }, {
    get: (target, key) => (key in target || typeof key === "symbol" ? target[key]
      : /^(query|closest|get|contains|matches)/.test(key) ? (key === "querySelectorAll" ? () => [] : () => null) : noop),
    set: (target, key, value) => { target[key] = value; return true; },
  });
  const nodes = new Map(), memory = new Map(), sent = [];
  const find = (key) => { if (!nodes.has(key)) nodes.set(key, element()); return nodes.get(key); };
  const store = { getItem: (key) => memory.get(key) ?? null, setItem: (key, value) => { memory.set(key, String(value)); }, removeItem: (key) => { memory.delete(key); },
    key: (n) => [...memory.keys()][n] ?? null, get length() { return memory.size; } };
  const observer = class { observe() {} disconnect() {} };
  const world = { console, setTimeout: (fn, ms) => (ms > 5000 ? 0 : setTimeout(fn, 0)), clearTimeout, setInterval: () => 0, clearInterval: noop,
    requestAnimationFrame: (fn) => setTimeout(fn, 0), queueMicrotask, URL, URLSearchParams, TextEncoder, TextDecoder, AbortController, Blob, structuredClone,
    crypto: globalThis.crypto, Intl, Event: class {}, CSS: { escape: String }, localStorage: store, sessionStorage: store,
    location: { href: "http://127.0.0.1/", origin: "http://127.0.0.1", search: "", hash: "", pathname: "/" }, history: { replaceState: noop, pushState: noop },
    navigator: { onLine: true, userAgent: "vm" }, addEventListener: noop, removeEventListener: noop, scrollTo: noop, matchMedia: () => ({ matches: false, addEventListener: noop }),
    MutationObserver: observer, ResizeObserver: observer, BroadcastChannel: class { postMessage() {} close() {} addEventListener() {} },
    fetch: async (url, options = {}) => {
      const body = options.body ? JSON.parse(options.body) : null;
      const { status, body: data } = answer(url, body) || { status: 200, body: {} };
      sent.push({ url, body });
      const text = JSON.stringify(data);
      return { ok: status < 400, status, headers: { get: () => null }, text: async () => text, json: async () => world.JSON.parse(text) };
    },
    document: { querySelector: find, getElementById: (id) => find("#" + id), querySelectorAll: () => [], createElement: element, addEventListener: noop,
      removeEventListener: noop, body: element(), documentElement: element(), visibilityState: "visible", activeElement: null, cookie: "", readyState: "complete" } };
  world.window = world.self = world.globalThis = world;
  vm.createContext(world);
  world.JSON = vm.runInContext("JSON", world); // The page knows its own plain objects only.
  vm.runInContext(SOURCE, world, { filename: "app.js" });
  const run = (code) => vm.runInContext(code, world);
  run(`
    var said = [], failedFiles = [], dialogs = [];
    showQuoteNotSavedModal = (words) => { dialogs.push(words); };
    renderMessages = (messages, tone, options = {}) => { const words = [messages].flat().join(" "); if (words) said.push(words); };
    showExportFailure = (messages) => { failedFiles.push([messages].flat().join(" ")); };
    logClientEvent = () => {}; waitForUiPaint = persistSessionFiles = async () => {}; loadProfiles = refreshSessionToken = async () => false; missingDetailFields = () => [];
    Object.assign(state, { quoteSessionId: "quote-00000001", browserRecoveryScope: "scope-synthetic-0001", activeAppView: "quote", isBooting: false, pricingDraftVersion: "${VERSION}",
      images: [{ name: "a.png", type: "image/png", data_url: "data:image/png;base64,AA==" }] });
    const startedJob = (type, more = {}) => ({ id: "job-refused-12345678", type, phase: "starting", startedAt: new Date().toISOString(), browserRecoveryScope: "scope-synthetic-0001", ...more });
  `);
  return { run, sent, json: (code) => JSON.parse(run(`JSON.stringify(${code})`)), wait: () => new Promise((resolve) => setTimeout(resolve, 60)) };
}

// A finished quote as the server holds it: one price from the reference, one typed; "b" is the reference after an admin changed it.
const FINISHED = `
  const reference = (mark) => ({ id: "synthetic-reference", source: "company", label: "Synthetic", currency: "SGD", tax: { label: "GST", rate: 0.09 },
    digest_sha256: "sha256:" + mark.repeat(64), items: [{ id: "vinyl", section: "Floors", description: "vinyl floor", unit: "sqm", sale_unit_price: 10.4 }] });
  const take = (mark, origin) => {
    state.pricingReferences = [reference(mark)];
    state.quoteCommercialSnapshot = { origin, pricing_basis: { currency: "SGD", source: "company", id: "synthetic-reference", digest: state.pricingReferences[0].digest_sha256 } };
  };
  Object.assign(state, { pricingReferenceId: "synthetic-reference", pricingReferenceSource: "company", quoteCommercialLifecycle: "EXISTING" });
  take("a", "initial_capture");
  setQuoteCurrencyControls("SGD"); elements.quoteExchangeRate.value = "1"; elements.clientName.value = "Synthetic Client";
  const priced = (id, variant, options, more = {}) => {
    const own = { source_basis_line_id: id, section: "Floors", description: id + " floor", quantity: 10, unit: "sqm", ...more };
    return normalizeOutputRow({ ...own, price_mode: "Priced", pricing_authority: buildPricingAuthority(variant, own, options) });
  };
  const rows = [priced("vinyl", "catalog", { price: 10.4, catalogItem: state.pricingReferences[0].items[0], reference: state.pricingReferences[0] }, { pricing_keyword: "vinyl" }),
    priced("door", "manual", { price: 500 })];
  const sections = [{ id: "floors", title: "Floors", lines: rows.map((one) => ({ id: one.source_basis_line_id, tag: "Include", text: one.description, quantity: 10, unit: "sqm",
    ...(one.pricing_keyword ? { pricing_keyword: one.pricing_keyword } : {}) })) }];
  Object.assign(state, { quoteSessionDraftSaveStarted: true, activeSidePanel: "basis", workflowStage: "completed", basisConfirmed: true, images: [],
    quoteBasisSections: canonicalQuoteBasisSections(sections), quoteBasis: canonicalQuoteBasis(quoteBasisFromSections(sections)), outputRows: rows, originalOutputRows: [...rows],
    lineItems: rows.map(normalizeLineItem), outputRevision: 1, downloadFile: { name: "quotation.xlsx", url: "/synthetic.xlsx", output_revision: 1 }, downloadFileRevision: 1 });
  rememberConfirmedQuoteSessionDraft("quote-00000001", quoteSessionDraftComparisonKey());
  draftFileContents.noteServerFiles("quote-00000001", []);
  rememberRecoveryAcknowledgedDraft("quote-00000001", state.pricingDraftVersion, quoteSessionDraftComparisonKey());
  const linesHeld = () => [state.lineItems.map((one) => one.pricing_authority?.variant).join(" "), state.pricingIssues.length];
  const facts = () => [state.workflowStage, state.basisConfirmed, Boolean(state.heldOutput), state.outputRows.map((one) => outputCellDisplayValue(one, "quoted_unit_price")).join(" ")];
  // The same rows after the quote was opened again.
  const reopened = (list) => JSON.parse(JSON.stringify(list)).map((one) => normalizeRestoredPricingRow(one, normalizeOutputRow));
`;
const FINISHED_FACTS = ["completed", true, false, "10.40 500.00"];
const ALL = ["pricing_reference_digest_mismatch", "pricing_reference_unavailable"];

// Confirm refused on a finished quote: what the page then holds, and each draft it saved, also on Back to Dashboard.
async function refusedConfirm({ refuse = refusals.pricing_reference_digest_mismatch, before = "", press = "confirmBasis()", after = "" } = {}) {
  let version = 1, asked = 0;
  const page = openPage((url, body) => {
    if (/normalize|pricing-selections/.test(url)) return typeof refuse === "function" ? refuse(body, asked += 1) : refuse;
    if (url === "/api/quote-sessions") return { status: 200, body: { status: "saved", quote_session: { session_id: body.session_id, draft_version: String(version += 1).repeat(64), pricing_ledger: { revision: 0, rows: {} } } } };
    return null;
  });
  page.run(FINISHED + before);
  await page.run(press);
  await page.wait();
  page.run(after);
  await page.run("saveQuoteBeforeLeaving({})");
  return { facts: page.json("facts()"), lines: page.json("linesHeld()"), said: page.json("[...said, ...dialogs]").at(-1) || "", saves: page.sent.filter((one) => one.url === "/api/quote-sessions").map((one) => one.body.draft_state) };
}

const cases = {
  // The same refusal reads the same at once and after a refresh that came before the answer.
  async start() {
    const words = {};
    for (const [name, refused] of Object.entries(refusals)) {
      const ways = {};
      for (const way of ["at once", "after a refresh"]) {
        const page = openPage((url) => (url === "/api/jobs" ? refused : url.startsWith("/api/jobs/") ? { status: 404, body: { error: "Not found", error_code: "NOT_FOUND" } } : null));
        page.run(`analysisInputSignature = () => ""; ensureQuoteSession = async () => "quote-00000001"; saveQuoteSessionDraftState = async () => null;`);
        await page.run(way === "at once" ? "handleDraftBasis()" : `state.activeJob = startedJob("draft"); resumeSavedJob()`);
        assert.deepEqual(page.json("[state.isAnalysisRunning, state.activeJob]"), [false, null], name);
        ways[way] = [page.json("said").filter((text) => text.startsWith("AI analysis")).at(-1), page.json("state.workflowStage")];
      }
      assert.deepEqual(ways["after a refresh"], ways["at once"], name);
      words[name] = ways["at once"][0];
    }
    console.log(JSON.stringify(words));
  },
  // So does a start whose save is refused, as another tab saved the quote or it is too long: the "Quote not saved" dialog,
  // never "AI analysis failed.".
  async notSaved() {
    for (const [name, refused] of Object.entries(refusals)) {
      const ways = {};
      for (const press of ["handleDraftBasis()", `state.activeJob = startedJob("draft"); resumeSavedJob()`]) {
        const page = openPage((url) => (url === "/api/quote-sessions" ? refused
          : url.startsWith("/api/jobs/") ? { status: 404, body: { error: "Not found", error_code: "NOT_FOUND" } } : null));
        page.run(`analysisInputSignature = () => ""; state.quoteSessionDraftSaveStarted = true;`);
        await page.run(press);
        await page.wait();
        ways[press] = page.json("dialogs").at(-1);
        assert.ok(ways[press], `${name}: ${press}`);
        assert.deepEqual(page.json("said"), [], `${name}: ${press}`);
        assert.equal(page.sent.some((one) => one.url === "/api/jobs"), false, `${name}: ${press}`);
      }
      assert.equal(new Set(Object.values(ways)).size, 1, `${name}: ${JSON.stringify(ways)}`);
    }
  },
  // So does a refused Excel or PDF.
  async files() {
    const words = {};
    for (const type of ["generate", "generate_pdf"]) for (const [name, refused] of Object.entries(refusals)) {
      const ways = {};
      for (const way of ["at once", "after a refresh"]) {
        const page = openPage((url) => (url === "/api/jobs" ? refused : null));
        page.run(`${FINISHED} saveQuoteSessionDraftState = async () => null; ensureQuoteSession = async () => "quote-00000001"; quoteCommercialReviewRequired = () => false; downloadFileIsFresh = () => false;`);
        await page.run(way === "at once" ? `handleGenerate({ viewPdf: ${type === "generate_pdf"} })`
          : `state.activeJob = startedJob("${type}", { outputRowsSchema: "swooshz.quote-output-rows.v1", viewPdf: ${type === "generate_pdf"}, submittedDraftVersion: "${VERSION}" }); resumeSavedJob()`);
        ways[way] = page.json("failedFiles").at(-1);
        assert.ok(ways[way], `${type}: ${name} says nothing ${way}`);
      }
      assert.equal(ways["after a refresh"], ways["at once"], `${type}: ${name}`);
      (words[type] ??= {})[name] = ways["at once"];
    }
    console.log(JSON.stringify(words));
  },
  // And an Excel or PDF whose save another tab's save refused: the "Quote not saved" dialog alone.
  async filesNotSaved() {
    for (const viewPdf of [false, true]) for (const press of [`handleGenerate({ viewPdf: ${viewPdf} })`,
      `state.activeJob = startedJob("${viewPdf ? "generate_pdf" : "generate"}", { outputRowsSchema: "swooshz.quote-output-rows.v1", viewPdf: ${viewPdf} }); resumeSavedJob()`]) {
      const page = openPage((url) => (url === "/api/quote-sessions" ? refusals.conflict : null));
      page.run(`${FINISHED} downloadFileIsFresh = () => false; elements.clientName.value = "Another Client";`);
      await page.run(press);
      await page.wait();
      assert.ok(page.json("dialogs").length, press);
      assert.deepEqual(page.json("failedFiles"), [], press);
      assert.equal(page.sent.some((one) => one.url === "/api/jobs"), false, press);
    }
  },
  // Staff changed nothing: the finished quote stays as it was and nothing is saved over it. Only when the request that saves
  // Confirm's prices fails may the server hold the quote half-way: leaving then saves the finished quote again, as it was (#209).
  async confirmAlone() {
    const failed = { status: 500, body: { status: "failed", errors: ["Failed."], error_code: "INTERNAL_ERROR" } };
    // The first request gives one price up and refuses one row; the second fails.
    const firstAnswer = (body) => ({ status: 200, body: { status: "normalized", selections: [{ source_basis_line_id: "vinyl", status: "refused", reason: "ineligible" }], line_items: body.line_items.map((row) => (row.source_basis_line_id === "vinyl" ? { ...row, pricing_authority: { variant: "historical" } } : row)) } });
    const resume = `state.activeJob = startedJob("confirm_basis", { id: newClientOperationId(), phase: "running" }); resumeSavedJob()`;
    const tried = {
      ...Object.fromEntries(ALL.map((reason) => [reason, { refuse: refusals[reason] }])),
      "pressed twice": { press: "confirmBasis().then(goToNextSidePanel)" },
      "a server fault": { refuse: failed },
      "refused at the second price request": { refuse: (body, asked) => (asked === 1 ? firstAnswer(body) : failed), savedAgain: true },
      "the reference changed before the second price request": { refuse: (body, asked) => (asked === 1 ? firstAnswer(body) : refusals.pricing_reference_digest_mismatch) },
      "refreshed during Confirm": { press: resume },
      "refreshed during Confirm, the review known": { before: `setQuoteCommercialReview("pricing_reference_digest_mismatch", "synthetic-reference", "company");`, press: resume },
    };
    for (const [name, how] of Object.entries(tried)) {
      const { facts, lines, said, saves } = await refusedConfirm(how);
      assert.ok(said, name + ": nothing is said");
      assert.deepEqual([facts, lines], [FINISHED_FACTS, ["catalog manual", 0]], name);
      assert.deepEqual(saves.map((draft) => [draft.workflowStage, draft.basisConfirmed, Boolean(draft.quoteCommercialReview), draft.outputRows.map((row) => row.pricing_authority.variant).join(" "),
        draft.lineItems.map((row) => row.pricing_authority.variant).join(" ")]), how.savedAgain ? [["completed", true, false, "catalog manual", "catalog manual"]] : [], name);
    }
  },
  // What staff did change is saved with the review, before or after the refused Confirm.
  async confirmAfterAChange() {
    const client = `elements.clientName.value = "Another Client"; queueQuoteSessionDraftStateSave({ quoteGenerated: true });`;
    for (const [name, how] of Object.entries({ before: { before: client }, after: { after: client } })) {
      const { facts, saves } = await refusedConfirm(how);
      assert.deepEqual(facts, FINISHED_FACTS, name);
      assert.deepEqual(saves.map((draft) => [draft.quoteDetails.client.name, Boolean(draft.quoteCommercialReview), draft.basisConfirmed]), [["Another Client", true, true]], name);
    }
    // Words typed in Output: Confirm sends the line without them, and that is never what is saved.
    const typed = await refusedConfirm({ before: `changeOutputRow(1, priced("door", "manual", { price: 500 }, { description: "wide door" }));` });
    assert.deepEqual([typed.facts, typed.saves.map((draft) => draft.lineItems.map((row) => row.description))], [FINISHED_FACTS, [["vinyl floor", "wide door"]]]);
    const { facts, saves } = await refusedConfirm({ before: `HeldOutput.clearForBasisChange(); state.quoteBasisSections[0].lines[1].text = "wide door"; state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections); state.basisConfirmed = false;` });
    assert.deepEqual(facts, ["basis_review", false, true, ""]);
    assert.equal(saves.at(-1).quoteBasisSections[0].lines[1].text, "wide door");
  },
  // An Output of before a new analysis: Download Excel names Confirm, and never says that a reference changed. Opened again, a
  // row staff reworded and one that lost its price look the same, so no reason about prices can be told from them.
  async olderOutput() {
    const CONFIRM = "Quote Basis changed since this Output was made. On the Quote Basis step, press Confirm Quotation Basis.";
    const reword = `changeOutputRow(0, normalizeOutputRow({ ...state.outputRows[0], description: "another floor", pricing_authority: { variant: "historical" } }));`;
    const rewordedBefore = `state.outputRows = [normalizeOutputRow({ ...state.outputRows[0], description: "another floor", pricing_authority: { variant: "historical" } }), state.outputRows[1]];`;
    const reason = (take, act = "", more = "") => {
      const page = openPage(() => null);
      page.run(`${FINISHED} queueQuoteSessionDraftStateSave = () => {};
        Object.assign(state, { activeSidePanel: "output", basisConfirmed: false, outputRows: reopened(rows), lineItems: reopened(rows).map(normalizeLineItem), originalOutputRows: [], downloadFile: null });
        ${take} ${act} ${more}`);
      assert.equal(page.run("outputIsOlder()"), true);
      return page.run("downloadButtonBlockReason(outputRowsValid(), false)");
    };
    for (const [take, act] of [
      [`take("b", "explicit_reselection");`], [`take("b", "explicit_reselection");`, reword],
      // Chosen again long ago and not changed since; the row reworded before the new analysis dropped what was held.
      [`take("a", "explicit_reselection");`, reword], [`take("a", "explicit_reselection");`, rewordedBefore],
      [`take("a", "initial_capture");`, reword],
    ]) assert.equal(reason(take, act), CONFIRM, `${take} ${act || ""}`);
    // A new analysis that only asked left no lines, so Confirm refuses, also once the questions are answered: the button of the
    // questions is named. The quote is opened again, which shows the earlier Output from the rows kept beside it.
    const asked = (answer) => `renderPricingMatches(state.outputRows);
      openBlockingClarifications([{ id: "q1", question: "Which floor?", status: "${answer ? "answered" : "open"}", answer: "${answer}" }]);
      renderPricingMatches(state.pricingMatches.map((row) => normalizeRestoredPricingRow(row, normalizeOutputRow)));
      setSidePanel("output", { force: true });
      if (state.lineItems.length || basisOutputLineCount()) throw new Error("a question and lines");`;
    for (const answer of ["", "The vinyl one"]) assert.equal(reason(`take("a", "initial_capture");`, reword, asked(answer)),
      "On the Quote Basis step, answer all clarification questions, then press Generate final Quote Basis.", answer);
    // Nobody can press Confirm in a quote opened to read.
    assert.equal(reason(`take("b", "explicit_reselection");`, "", "state.quoteViewOnly = true;"), "Price every row first.");
  },
};
cases[process.argv[2]]().catch((error) => { console.error(error); process.exitCode = 1; });
