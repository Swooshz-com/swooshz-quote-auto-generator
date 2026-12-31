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
      sent.push({ url, body }); // Also one whose answer never comes: answer() throws.
      const { status, body: data } = answer(url, body) || { status: 200, body: {} };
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
    logClientEvent = () => {}; waitForUiPaint = persistSessionFiles = async () => {}; loadProfiles = refreshSessionToken = async () => false; missingDetailFields = () => []; uploadBlockReason = () => "";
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
// Staff type another size on its Quote Basis: that clears Output and the confirmation, but not the step.
const LINE_RESIZED = `replaceChangedMarkup = () => {}; queueQuoteSessionDraftStateSave = () => {};
  if (!applyBasisFreeQuantity("floors", 1, "12")) throw new Error("the size was not taken");`;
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

// Re-Analyse on that finished quote, with its picture and saved at `stage`, ending without a result: what the page then holds,
// and each save with its draft, by the press and by Back to Dashboard. `refuseSave` and `start` are the server's answers.
async function refusedAnalysis({ refuseSave = null, start, poll = null, stage = "completed", before = "", press = "handleDraftBasis()" }) {
  let version = 1;
  const page = openPage((url, body) => {
    if (url === "/api/quote-sessions") return refuseSave || { status: 200, body: { status: "saved", quote_session: { session_id: body.session_id, draft_version: String(version += 1).repeat(64), pricing_ledger: { revision: 0, rows: {} } } } };
    if (url === "/api/jobs") return start;
    if (url.startsWith("/api/jobs/")) return poll || { status: 404, body: { error: "Not found", error_code: "NOT_FOUND" } };
    return null;
  });
  page.run(`${FINISHED} setWorkflowStage("${stage}");
    state.images = [{ name: "a.png", type: "image/png", data_url: "data:image/png;base64,AA==" }];
    rememberConfirmedQuoteSessionDraft("quote-00000001", quoteSessionDraftComparisonKey());
    draftFileContents.noteServerFiles("quote-00000001", sessionFileRecordsFromDraft());
    rememberRecoveryAcknowledgedDraft("quote-00000001", state.pricingDraftVersion, quoteSessionDraftComparisonKey());
    analysisInputSignature = () => ""; replaceChangedMarkup = () => {}; // The stand-in screen cannot draw the Quote Basis card.
    const onServer = quoteSessionDraftComparisonKey(); ${before}`);
  const saves = () => page.sent.filter((one) => one.url === "/api/quote-sessions").map(({ body }) => ({ draft: body.draft_state, generated: body.status.quote_generated }));
  await page.run(press);
  await page.wait();
  const byPress = saves();
  await page.run("saveQuoteBeforeLeaving({})");
  const same = ({ draft }) => page.run(`quoteSessionDraftComparisonKey(${JSON.stringify(draft)}) === onServer`);
  return { facts: page.json("facts()"), opensOutput: page.run("hasCompletedQuoteBasis()"), said: page.json("[...said, ...dialogs]").at(-1) || "", byPress, onLeaving: saves().slice(byPress.length), same,
    asked: page.sent.some((one) => one.url === "/api/jobs") };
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
  // Staff changed nothing and Re-Analyse ends without a result: the finished quote stays as it was. The one save before the
  // start holds the quote as the server has it, with its Excel, and nothing is saved after it.
  async analysisAlone() {
    const { conflict, ...starts } = refusals;
    const review = refusals.pricing_reference_digest_mismatch;
    const resume = `state.activeJob = startedJob("draft"); resumeSavedJob()`;
    const run = { job_id: "job-refused-12345678", generation_run_id: "run-00000001" };
    const failed = { status: "failed", errors: ["Failed."], error_reference: "ERR-0000ABCD", error_code: "ANALYSIS_FAILED" };
    const tried = {
      ...Object.fromEntries(Object.entries(starts).map(([name, start]) => [name, { start }])),
      ...Object.fromEntries(ALL.map((reason) => [`${reason}, refused at the save`, { refuseSave: refusals[reason], asked: false }])),
      "changed in another tab": { refuseSave: conflict, asked: false },
      "no answer": { start: { status: 502, body: {} }, poll: { status: 502, body: {} } },
      "started, then failed": { start: { status: 202, body: { ...run, status: "queued" } }, poll: { status: 200, body: { ...run, ...failed, result: { ...run, ...failed } } } },
      "refreshed before the answer": { start: review, press: resume },
      // Download Excel leaves "generating", which is only this page waiting (#429), and an Excel that failed after a refresh "details_review".
      ...Object.fromEntries(["generating", "details_review"].flatMap((stage) => [[`${stage}, reference changed`, { stage, start: review }], [`${stage}, too many requests`, { stage, start: starts["too many requests"] }]])),
      // The server takes a draft that holds the review, without its prices, so that one is never sent.
      "refreshed, the review known": { start: review, press: resume, before: `setQuoteCommercialReview("pricing_reference_digest_mismatch", "synthetic-reference", "company");`, saves: 0 },
    };
    for (const [name, { asked = true, saves = 1, ...how }] of Object.entries(tried)) {
      const ended = await refusedAnalysis(how);
      assert.ok(ended.said, name + ": nothing is said");
      assert.deepEqual([ended.facts, ended.asked, ended.onLeaving.length], [[how.stage && how.stage !== "generating" ? how.stage : "completed", ...FINISHED_FACTS.slice(1)], asked, 0], name);
      assert.deepEqual(ended.byPress.map((save) => [ended.same(save), save.generated]), Array(saves).fill([true, true]), name);
    }
  },
  // What staff did change is saved before the start, and a harmless change leaves the Excel to the server's own check.
  async analysisAfterAChange() {
    const { byPress, onLeaving, facts } = await refusedAnalysis({ start: refusals.pricing_reference_digest_mismatch, before: `elements.clientName.value = "Another Client";` });
    assert.deepEqual([facts, onLeaving.length], [FINISHED_FACTS, 0]);
    assert.deepEqual(byPress.map(({ draft, generated }) => [draft.quoteDetails.client.name, draft.workflowStage, generated]), [["Another Client", "completed", true]]);
    // A quote that has to be confirmed again is no longer finished: Output asks for Confirm.
    const resized = await refusedAnalysis({ start: refusals.pricing_reference_digest_mismatch, before: LINE_RESIZED });
    assert.deepEqual([resized.facts, resized.opensOutput], [["basis_review", false, true, ""], false]);
  },
  // The sign-in ends while the analysis starts: the copy kept for the next sign-in, and the quote opened from it, are the
  // finished quote, known as the one the server holds.
  async analysisAndSignIn() {
    const page = openPage(() => null);
    page.run(`${FINISHED} setWorkflowStage("analyzing"); var kept = JSON.parse(JSON.stringify(buildRecoverySnapshot(authenticationRecoveryDraftSnapshot())));`);
    assert.equal(page.run("kept.workflowStage"), "completed");
    page.run("forgetRecoveryAcknowledgedDraft(); replaceChangedMarkup = () => {};");
    await page.run("applyQuoteSessionSnapshot(kept, { suppressAutomaticOperations: true })");
    assert.deepEqual(page.json("facts()"), FINISHED_FACTS);
    assert.ok(page.run("recoveryAcknowledgement() !== null"), "the copy counts as changed");
    const resized = openPage(() => null);
    resized.run(FINISHED + LINE_RESIZED);
    assert.equal(resized.run("authenticationRecoveryDraftSnapshot().workflowStage"), "basis_review");
  },
  // An earlier page saved "analyzing" for each first analysis. Opened after a finished quote and changed, such a quote is saved
  // at a step of its own, never at the one of the quote before it.
  async savedWhileAnalysing() {
    for (const [name, keep, stage] of [["pictures only", "quoteBasisSections: [], quoteBasis: {}, ", "ready_to_analyze"], ["a basis not confirmed", "", "basis_review"]]) {
      const page = openPage((url, body) => (url === "/api/quote-sessions" ? { status: 200, body: { status: "saved", quote_session: { session_id: body.session_id, draft_version: "3".repeat(64), pricing_ledger: { revision: 0, rows: {} } } } } : null));
      page.run(`${FINISHED} replaceChangedMarkup = () => {}; loadSessionFileMap = async () => new Map([["picture", { name: "a.png", type: "image/png", data_url: "data:image/png;base64,AA==" }]]);
        var earlier = JSON.parse(JSON.stringify({ ...buildSessionSnapshot(), ${keep}workflowStage: "analyzing", basisConfirmed: false, lineItems: [], outputRows: [], originalOutputRows: [], downloadFile: null,
          images: [{ name: "a.png", type: "image/png", session_file_key: "picture" }], quoteSessionId: "quote-00000002", activeJob: null }));`);
      await page.run(`applyQuoteSessionSnapshot(earlier, { sessionId: "quote-00000002", serverDraftVersion: "${"2".repeat(64)}", forceQuoteView: true })`);
      page.run(`elements.clientName.value = "Another Client";`);
      await page.run("saveQuoteBeforeLeaving({})");
      const saved = page.sent.filter((one) => one.url === "/api/quote-sessions").map(({ body }) => [body.session_id, body.draft_state.quoteDetails.client.name, body.draft_state.workflowStage]);
      assert.deepEqual(saved, [["quote-00000002", "Another Client", stage]], name);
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
  // Confirm, a change and an Excel run on a quote that was deleted meanwhile (#209) all name the deletion, and Reset Draft adds
  // no other reason.
  async deletedQuote() {
    const words = {};
    const press = { "Confirm after a change": `elements.clientName.value = "Another Client"; confirmBasis()`, "a change": `elements.clientName.value = "Another Client"; saveQuoteBeforeLeaving({})`,
      "an Excel run": `generationFailureMessages(${JSON.stringify(refusals.run)}, state.pricingDraftVersion)`,
      "Reset Draft": `settlePricingSelection({ status: 409, data: ${JSON.stringify(refusals.save.body)} }, state.pricingDraftVersion, {}); resetPricesNotGiven({ status: 409, data: ${JSON.stringify(refusals.save.body)} })` };
    for (const [name, act] of Object.entries(press)) {
      const page = openPage((url, body) => (url === "/api/quote-sessions" ? refusals.save
        : /normalize/.test(url) ? { status: 200, body: { status: "normalized", line_items: body.line_items } } : null));
      page.run(FINISHED);
      const told = await page.run(act);
      await page.wait();
      page.run("quoteSaveConflict.report()");
      words[name] = [page.json("dialogs").at(-1), Array.isArray(told) ? told.length : 0];
    }
    console.log(JSON.stringify(words));
  },
  // The save before Re-Analyse gets no answer and never arrives, and a colleague saves the quote (#209): a page that holds
  // nothing of staff's own does not tell them that Reopen drops their changes, and Back asks nothing.
  async nothingNew() {
    const words = {};
    for (const [name, change] of [["nothing of their own", ""], ["a change of their own", `elements.clientName.value = "Another Client";`],
      ["a Re message half typed", `elements.basisChatOverlay.hidden = false; elements.basisChatPrompt.value = "A darker tile";`]]) {
      let lost = true;
      const page = openPage((url) => {
        if (url !== "/api/quote-sessions") return null;
        if (lost) throw new TypeError("Synthetic: no answer");
        return refusals.conflict;
      });
      page.run(`${FINISHED} analysisInputSignature = () => ""; replaceChangedMarkup = () => {};
        state.images = [{ name: "a.png", type: "image/png", data_url: "data:image/png;base64,AA==" }];
        rememberConfirmedQuoteSessionDraft("quote-00000001", quoteSessionDraftComparisonKey());
        draftFileContents.noteServerFiles("quote-00000001", sessionFileRecordsFromDraft());
        rememberRecoveryAcknowledgedDraft("quote-00000001", state.pricingDraftVersion, quoteSessionDraftComparisonKey()); ${change}`);
      await page.run("handleDraftBasis()");
      const leaves = await page.run("saveQuoteBeforeLeaving({})");
      lost = false;
      await page.run("handleDraftBasis()");
      const again = page.json("dialogs").at(-1);
      page.run("dialogs.length = 0; logout.otherTabs = new Map();");
      const logout = page.json("logout.losses('').map(({ kind }) => kind)");
      await page.run("returnToDashboard()");
      words[name] = [again, page.json("dialogs").at(-1) || "", page.json("state.activeAppView"), logout, leaves];
    }
    // Each of these alone is something to lose, though the quote itself is as the server has it.
    const chat = `Object.assign(state.basisChat, `;
    for (const [name, open] of [["an entry that could not be kept", `entryNotKept = { text: "7", sessionId: "quote-00000001" };`],
      ["a Re question that waits", `${chat}{ completionNotice: { kind: "clarification", message: "Which floor?" } });`],
      ["a Re reply on its way", `${chat}{ authorityOwner: { status: "running" } });`], ["a Re proposal", `${chat}{ proposal: {}, authorityOwner: { status: "proposal" } });`],
      ["a file list still owed", `draftFileContents.noteServerFiles("quote-00000001", []);`], ["nothing", ""]]) {
      const page = openPage(() => null);
      page.run(`${FINISHED} state.images = [{ name: "a.png", type: "image/png", data_url: "data:image/png;base64,AA==" }];
        rememberConfirmedQuoteSessionDraft("quote-00000001", quoteSessionDraftComparisonKey());
        draftFileContents.noteServerFiles("quote-00000001", sessionFileRecordsFromDraft());
        rememberRecoveryAcknowledgedDraft("quote-00000001", state.pricingDraftVersion, quoteSessionDraftComparisonKey());
        requireQuoteDraftReopen(); ${open}`);
      await page.run("returnToDashboard()");
      assert.deepEqual([page.json("dialogs.length"), page.json("state.activeAppView")], name === "nothing" ? [0, "dashboard"] : [1, "quote"], name);
    }
    console.log(JSON.stringify(words));
  },
  // A half-typed Re message whose box cannot open again is said whole, also after another refresh (#209).
  async longReMessage() {
    const text = "A darker tile, please. ".repeat(43).trim();
    const page = openPage(() => null);
    page.run(`halfTypedReMessage.restore({ quoteSessionId: "quote-00000001", reMessage: { text: ${JSON.stringify(text)}, sectionId: "gone", lineIndex: 0, sessionId: "quote-00000001" } });
      halfTypedReMessage.sayIfNotPutBack(); sayEntryNotKept();
      entryNotKept = recoveryEntryNotKept(JSON.parse(JSON.stringify(buildRecoverySnapshot()))); sayEntryNotKept();`);
    const said = page.json("dialogs");
    assert.equal(said.length, 2);
    for (const words of said) assert.ok(words.startsWith(`You were typing "${text}" when this page was left, and it was not saved.`), words);
  },
  // The save before Re-Analyse gets no answer, the pricing reference changes and the page is refreshed: a quote staff did not
  // change keeps its total and Excel, as nothing is saved when they leave it (#250).
  async lostSaveThenReview() {
    let lost = true;
    const page = openPage((url) => {
      if (url === "/api/quote-sessions" && lost) throw new TypeError("Synthetic: no answer");
      return null;
    });
    page.run(`${FINISHED} analysisInputSignature = () => ""; replaceChangedMarkup = () => {};
      state.images = [{ name: "a.png", type: "image/png", data_url: "data:image/png;base64,AA==" }];
      rememberConfirmedQuoteSessionDraft("quote-00000001", quoteSessionDraftComparisonKey());
      draftFileContents.noteServerFiles("quote-00000001", sessionFileRecordsFromDraft());
      rememberRecoveryAcknowledgedDraft("quote-00000001", state.pricingDraftVersion, quoteSessionDraftComparisonKey());`);
    await page.run("handleDraftBasis()");
    lost = false;
    page.run("saveSessionState(); var kept = JSON.parse(JSON.stringify(buildRecoverySnapshot())); forgetRecoveryAcknowledgedDraft(); take('b', 'initial_capture');");
    await page.run("applyQuoteSessionSnapshot(kept, { suppressAutomaticOperations: true })");
    page.run(`setQuoteCommercialReview("pricing_reference_digest_mismatch", "synthetic-reference", "company"); acknowledgePricingReviewInDraft();`);
    const before = page.sent.length;
    assert.equal(await page.run("saveQuoteBeforeLeaving({})"), true);
    assert.deepEqual(page.sent.slice(before).map((one) => one.url), []);
  },
  // A change whose save got no answer, put back by staff while the quote's prices need a review (#209): leaving the quote sends
  // what the page shows only when the server took the change, so the quote never loses its prices for nothing.
  async undone() {
    for (const [name, { arrived, reads = true, meanwhile = "", saves, leaves }] of Object.entries({
      "the save arrived": { arrived: true, saves: ["Another Client", "Synthetic Client"], leaves: true },
      "the save never arrived": { arrived: false, saves: ["Another Client"], leaves: true },
      "the server cannot say": { arrived: true, reads: false, saves: ["Another Client"], leaves: false },
      "another quote was opened meanwhile": { arrived: true, meanwhile: `state.quoteSessionId = "quote-00000002"; state.pricingDraftVersion = "${"9".repeat(64)}";`,
        saves: ["Another Client"], leaves: false },
    })) {
      let version = 1, lost = true;
      const session = () => ({ session_id: "quote-00000001", draft_version: String(version).repeat(64), pricing_ledger: { revision: 0, rows: {} } });
      const page = openPage((url) => {
        if (url.startsWith("/api/quote-sessions/")) {
          page.run(meanwhile);
          return reads ? { status: 200, body: { quote_session: session() } } : { status: 503, body: { error_code: "CAPACITY_UNAVAILABLE" } };
        }
        if (url !== "/api/quote-sessions") return null;
        version += !lost || arrived ? 1 : 0;
        if (lost) throw new TypeError("Synthetic: no answer");
        return { status: 200, body: { status: "saved", quote_session: session() } };
      });
      page.run(`${FINISHED} elements.clientName.value = "Another Client";`);
      assert.equal(await page.run("saveQuoteBeforeLeaving({})"), false, name);
      lost = false;
      page.run(`setQuoteCommercialReview("pricing_reference_digest_mismatch", "synthetic-reference", "company"); elements.clientName.value = "Synthetic Client";`);
      assert.equal(await page.run("saveQuoteBeforeLeaving({})"), leaves, name);
      assert.deepEqual(page.sent.filter((one) => one.url === "/api/quote-sessions").map(({ body }) => body.draft_state.quoteDetails.client.name), saves, name);
    }
  },
  // An analysis the server does not know and this page never heard had started, as the sign-in ended first or the start never
  // got there (#209): never "failed", and never its quote that is gone. One that had started is still told as before.
  async neverStarted() {
    const words = {};
    for (const [name, job, press] of [
      ["kept over a sign-in", `jobKeptForSignIn(startedJob("draft"))`, "resumeSavedJob()"],
      ["asked for by Re-Analyse", `startedJob("draft", { phase: "running" })`, "handleDraftBasis()"],
      ["had started", `startedJob("draft", { phase: "running", generationRunId: "run-20261226-000000-00000001" })`, "resumeSavedJob()"],
    ]) {
      const page = openPage((url) => (url.startsWith("/api/jobs/") ? refusals.gone : null));
      page.run(`analysisInputSignature = () => "synthetic"; state.activeJob = { ...${job}, inputSignature: "synthetic" };`);
      await page.run(press);
      assert.deepEqual([page.json("[state.isAnalysisRunning, state.activeJob]"), page.sent.some((one) => one.url === "/api/jobs")], [[false, null], false], name);
      words[name] = page.json("said").at(-1);
    }
    console.log(JSON.stringify(words));
  },
};
cases[process.argv[2]]().catch((error) => { console.error(error); process.exitCode = 1; });
