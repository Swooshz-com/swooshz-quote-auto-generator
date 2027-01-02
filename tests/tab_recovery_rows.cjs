// #209 review rows on each tab's browser copy, run on the production code read from webapp/static/app.js with a
// synthetic window (localStorage only). Each case prints one JSON result for tests/test_tab_recovery_rows.py.
// Usage: node tests/tab_recovery_rows.cjs <case> [json input]
const fs = require("fs");
const assert = require("assert");

const source = fs.readFileSync("webapp/static/app.js", "utf8");
const quoteSavePaceSource = source.match(/^class QuoteSavePace \{[^]*?^\}/m)[0];

// One top-level declaration of app.js: a function, a class or a `const name = ...;` statement, by brace depth.
function extract(name) {
  const match = new RegExp(`^(?:async function ${name}\\(|function ${name}\\(|class ${name} \\{|const ${name} = )`, "m").exec(source);
  assert.ok(match, `Missing production declaration ${name}`);
  const start = match.index;
  if (match[0].endsWith("= ") && source.startsWith("new Map(", start + match[0].length)) return source.slice(start, source.indexOf(");\n", start) + 2);
  // A function's body opens after its parameter list, which may hold a `= {}` default.
  let from = start;
  if (match[0].endsWith("(")) {
    let parens = 0;
    for (from = start + match[0].length - 1; from < source.length; from += 1) {
      if (source[from] === "(") parens += 1;
      if (source[from] === ")" && --parens === 0) break;
    }
  }
  const open = source.indexOf("{", from);
  let depth = 0;
  for (let index = open; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    if (source[index] === "}" && --depth === 0) {
      const end = source[index + 1] === ")" && source[index + 2] === ";" ? index + 3 : index + 1;
      return source.slice(start, end);
    }
  }
  throw new Error(`Unclosed production declaration ${name}`);
}

// What the page knows a 3D file by: its kind, and whether only the server holds it (#447).
const DESIGN_RULES = ["DESIGN_FILE_TYPES", "referenceFileType", "isDesignReference", "isHeldDesign", "referenceFileIsHere"];

function constant(name) {
  const match = new RegExp(`^const ${name} = (.+);$`, "m").exec(source);
  assert.ok(match, `Missing production constant ${name}`);
  return `const ${name} = ${match[1]};`;
}

// A synthetic localStorage: the Storage methods the app calls.
function syntheticStorage(entries = {}) {
  const values = new Map(Object.entries(entries));
  return {
    get length() { return values.size; },
    key(index) { return [...values.keys()][index] ?? null; },
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); },
    snapshot() { return Object.fromEntries(values); },
  };
}

const cases = {
  // PR 522 G2 L1: a finished Quote Basis chat proposal (or its running owner) is work only this page holds.
  chatProposal() {
    const state = { quoteSessionId: "quote-synthetic-1", pricingDraftVersion: "a".repeat(64), activeJob: null,
      basisChat: { proposal: null, authorityOwner: null } };
    const program = [
      "isPlainObject", "safeQuoteSessionId", "validQuoteDraftVersion", "recoveryDraftFingerprint",
      "setRecoveryAcknowledgedDraft", "rememberRecoveryAcknowledgedDraft", "forgetRecoveryAcknowledgedDraft",
      "recoveryCleanDraftVersion", "buildRecoverySnapshot",
      // Named only where this build has them, so the same case also runs on the code before them.
      ...["recoveryDraftValueFingerprint", "recoveryCleanMarker", "recoveryAcknowledgement", "recoveryWorkIsOpen"]
        .filter((name) => source.includes(`function ${name}(`)),
    ].map(extract).join("\n");
    const run = new Function("state", "quoteSessionDraftComparisonKey", `
      let recoveryAcknowledgedDraft = { sessionId: "", version: "", fingerprint: "", draft: "" };
      const ownQuoteSaves = { page: "page-1" }, halfTypedReMessage = { now: () => null }, entryNotKept = null, filesNotCopied = null, filesWaiting = { files: [] };
      ${program}
      const draftKey = JSON.stringify({ quoteBasisSections: [], lineItems: [] });
      rememberRecoveryAcknowledgedDraft(state.quoteSessionId, state.pricingDraftVersion, draftKey);
      const results = {};
      results.idle = recoveryCleanDraftVersion();
      // What the tab's browser copy says about the server's draft; a copy saved for a sign-in again drops the chat.
      const stored = (basisChat = state.basisChat) => buildRecoverySnapshot({ basisChat }).cleanAt;
      results.idleStored = stored();
      state.basisChat.proposal = { text: "Synthetic proposal" };
      results.proposal = recoveryCleanDraftVersion();
      results.proposalStored = stored();
      results.proposalDroppedStored = stored(null);
      state.basisChat.proposal = null;
      state.basisChat.authorityOwner = { status: "running" };
      state.activeJob = { type: "basis_chat" };
      results.running = recoveryCleanDraftVersion();
      results.runningDroppedStored = stored(null);
      state.basisChat.authorityOwner = null;
      state.activeJob = null;
      results.decided = recoveryCleanDraftVersion();
      return results;
    `);
    return run(state, () => JSON.stringify({ quoteBasisSections: [], lineItems: [] }));
  },

  // PR 522 G2 L2: the 24-hour idle clean-up keeps a tab's held ("Quote not saved") copy and its files.
  idleCleanup() {
    const now = Date.UTC(2026, 11, 15);
    const day = 24 * 60 * 60 * 1000;
    const ids = { held: "a".repeat(32), clean: "b".repeat(32), viewOnly: "c".repeat(32), recent: "d".repeat(32), self: "e".repeat(32),
      closedUnsaved: "1".repeat(32), closedEntry: "2".repeat(32), newQuote: "3".repeat(32), emptyQuote: "4".repeat(32),
      newQuoteFile: "5".repeat(32), savedQuoteFile: "6".repeat(32), otherQuoteFile: "7".repeat(32) };
    const copy = (fields) => JSON.stringify({ version: 1, browserRecoveryScope: "scope-1", quoteSessionId: "quote-synthetic-1", ...fields });
    const entries = {
      [`swooshz_quote_session_v2:${ids.held}`]: copy({ pricingDraftVersion: false }),
      [`swooshz_workspace_view_v2:${ids.held}`]: "{}",
      [`swooshz_tab_seen_v1:${ids.held}`]: String(now - 2 * day),
      // Closed before its last change was saved, or while a box held something the quote could not take (#209).
      [`swooshz_quote_session_v2:${ids.closedUnsaved}`]: copy({ quoteSessionDraftSaveStarted: true, pricingDraftVersion: "f".repeat(64), draftFingerprint: "changed", cleanAt: { version: "f".repeat(64), draft: "saved" } }),
      [`swooshz_tab_seen_v1:${ids.closedUnsaved}`]: String(now - 2 * day),
      [`swooshz_quote_session_v2:${ids.closedEntry}`]: copy({ quoteSessionDraftSaveStarted: true, pricingDraftVersion: "f".repeat(64), draftFingerprint: "saved", cleanAt: { version: "f".repeat(64), draft: "saved" },
        entryNotKept: { text: "abc", sessionId: "quote-synthetic-1" } }),
      [`swooshz_tab_seen_v1:${ids.closedEntry}`]: String(now - 2 * day),
      // Still on Upload, so nothing but this copy has it; one with nothing in it holds no work.
      [`swooshz_quote_session_v2:${ids.newQuote}`]: copy({ quoteSessionId: "", activeAppView: "quote", images: [{ name: "synthetic.png" }] }),
      [`swooshz_tab_seen_v1:${ids.newQuote}`]: String(now - 2 * day),
      [`swooshz_quote_session_v2:${ids.emptyQuote}`]: copy({ quoteSessionId: "", activeAppView: "quote", images: [] }),
      [`swooshz_tab_seen_v1:${ids.emptyQuote}`]: String(now - 2 * day),
      // A file that was not added (#429): the only work of a new quote, none of a saved one, and none of a quote it was not chosen for.
      [`swooshz_quote_session_v2:${ids.newQuoteFile}`]: copy({ quoteSessionId: "", activeAppView: "quote", images: [], filesWaiting: [{ name: "stand.pdf", sessionId: "" }] }),
      [`swooshz_tab_seen_v1:${ids.newQuoteFile}`]: String(now - 2 * day),
      [`swooshz_quote_session_v2:${ids.savedQuoteFile}`]: copy({ quoteSessionDraftSaveStarted: true, pricingDraftVersion: "f".repeat(64), draftFingerprint: "saved", cleanAt: { version: "f".repeat(64), draft: "saved" },
        filesWaiting: [{ name: "stand.pdf", sessionId: "quote-synthetic-1" }] }),
      [`swooshz_tab_seen_v1:${ids.savedQuoteFile}`]: String(now - 2 * day),
      [`swooshz_quote_session_v2:${ids.otherQuoteFile}`]: copy({ quoteSessionId: "", activeAppView: "quote", images: [], filesWaiting: [{ name: "stand.pdf", sessionId: "quote-synthetic-2" }] }),
      [`swooshz_tab_seen_v1:${ids.otherQuoteFile}`]: String(now - 2 * day),
      [`swooshz_quote_session_v2:${ids.clean}`]: copy({ quoteSessionDraftSaveStarted: true, pricingDraftVersion: "f".repeat(64), draftFingerprint: "saved", cleanAt: { version: "f".repeat(64), draft: "saved" } }),
      [`swooshz_tab_seen_v1:${ids.clean}`]: String(now - 2 * day),
      [`swooshz_quote_session_v2:${ids.viewOnly}`]: copy({ pricingDraftVersion: false, quoteViewOnly: true }),
      [`swooshz_tab_seen_v1:${ids.viewOnly}`]: String(now - 2 * day),
      [`swooshz_quote_session_v2:${ids.recent}`]: copy({ pricingDraftVersion: "f".repeat(64) }),
      [`swooshz_tab_seen_v1:${ids.recent}`]: String(now - 60 * 1000),
    };
    const localStorage = syntheticStorage(entries);
    const window = { localStorage, sessionStorage: syntheticStorage() };
    const declarations = ["isPlainObject", "safeQuoteSessionId", "BrowserTabRecovery", "FilesWaiting", ...(source.includes("class OwnQuoteSaves {") ? ["OwnQuoteSaves"] : []),
      ...["recoveryRecordIsHeld", "recoveryRecordHasUnsavedDraft", "recoveryCopyMissesFile", "isOpenSavedQuoteCopy", "savedQuoteCopyIsUnsaved", "recoveryEntryNotKept", "recoveryReMessage", "recoveryCopyFingerprint", "newQuoteHasWork", "newQuoteCopyHasWork"]
        .filter((name) => source.includes(`function ${name}(`))].map(extract).join("\n");
    const run = new Function("window", "now", "selfId", `
      const currentBrowserRecoveryScope = () => "scope-1";
      ${["QUOTE_SESSION_STORAGE_KEY", "WORKSPACE_VIEW_STORAGE_KEY", "DASHBOARD_OPERATION_STORAGE_KEY", "AUTH_RECOVERY_STORAGE_KEY",
        "TAB_SEEN_STORAGE_KEY", "TAB_RECORD_MAX_IDLE_MS",
        ...["OWN_SAVES_STORAGE_KEY", "TAB_HALF_DONE_STORAGE_KEY"].filter((name) => source.includes(`const ${name} =`))].map(constant).join("\n")}
      ${extract("LEGACY_TAB_RECORD_KEYS")}
      ${declarations}
      // The app's own wiring of its tab records, with this synthetic window and clock.
      ${extract("browserTabRecovery").replace("legacyKeys: LEGACY_TAB_RECORD_KEYS,", "legacyKeys: LEGACY_TAB_RECORD_KEYS, windowRef: window, now: () => now,")}
      browserTabRecovery.tabId = selfId;
      return browserTabRecovery.removeIdleTabRecords().sort();
    `);
    const removed = run(window, now, ids.self);
    return { ids, removed, kept: Object.keys(localStorage.snapshot()).sort() };
  },

  // #429 row 34: this tab takes over a closed tab's quote while its own copy names a file that was not added. own: the sign-in
  // that own copy is of.
  ownRedCards({ own }) {
    const ids = { self: "a".repeat(32), closed: "b".repeat(32) };
    const copy = (browserRecoveryScope, name, sessionId) => JSON.stringify({ version: 1, browserRecoveryScope, quoteSessionId: sessionId, filesWaiting: [{ name, type: "application/pdf", size: 9, sessionId }] });
    const localStorage = syntheticStorage({
      [`swooshz_quote_session_v2:${ids.self}`]: copy(own, "own.pdf", "quote-synthetic-1"),
      [`swooshz_quote_session_v2:${ids.closed}`]: copy("scope-1", "closed.pdf", "quote-synthetic-2"),
    });
    new Function("window", "ids", `
      ${["QUOTE_SESSION_STORAGE_KEY", "WORKSPACE_VIEW_STORAGE_KEY", "DASHBOARD_OPERATION_STORAGE_KEY", "AUTH_RECOVERY_STORAGE_KEY", "OWN_SAVES_STORAGE_KEY", "TAB_SEEN_STORAGE_KEY", "TAB_HALF_DONE_STORAGE_KEY"].map(constant).join("\n")}
      ${["isPlainObject", "safeQuoteSessionId", "LEGACY_TAB_RECORD_KEYS", "BrowserTabRecovery", "FilesWaiting"].map(extract).join("\n")}
      ${extract("browserTabRecovery").replace("legacyKeys: LEGACY_TAB_RECORD_KEYS,", "legacyKeys: LEGACY_TAB_RECORD_KEYS, windowRef: window,")}
      browserTabRecovery.tabId = ids.self;
      browserTabRecovery.takeQuoteOf(ids.closed);
    `)({ localStorage, sessionStorage: syntheticStorage() }, ids);
    return Object.entries(localStorage.snapshot()).filter(([key]) => key.startsWith("swooshz_quote_session_v2:"))
      .map(([key, value]) => [key === `swooshz_quote_session_v2:${ids.self}`, JSON.parse(value).filesWaiting.map(({ name }) => name)]);
  },

  // #209 rows 42 and 68: the records left for a sign-in (keepScope; "" is Logout), and storage the browser refuses.
  recordsByPerson() {
    const tab = (letter) => letter.repeat(32);
    const copy = (scope) => JSON.stringify({ version: 1, browserRecoveryScope: scope, quoteSessionId: "quote-synthetic-1" });
    const recordNames = ["QUOTE_SESSION_STORAGE_KEY", "WORKSPACE_VIEW_STORAGE_KEY", "DASHBOARD_OPERATION_STORAGE_KEY", "AUTH_RECOVERY_STORAGE_KEY", "OWN_SAVES_STORAGE_KEY"];
    const tabs = (window) => new Function("window", `
      ${[...recordNames, "TAB_SEEN_STORAGE_KEY", "TAB_RECORD_MAX_IDLE_MS"].map(constant).join("\n")}
      ${["LEGACY_TAB_RECORD_KEYS", "BrowserTabRecovery"].map(extract).join("\n")}
      return new BrowserTabRecovery({ recordKeys: [${recordNames.join(", ")}], legacyKeys: LEGACY_TAB_RECORD_KEYS, quoteRecordKey: QUOTE_SESSION_STORAGE_KEY, windowRef: window });
    `)(window);
    const left = (keepScope) => {
      const localStorage = syntheticStorage({
        [`swooshz_quote_session_v2:${tab("a")}`]: copy("first"), [`swooshz_workspace_view_v2:${tab("a")}`]: copy("first"), [`swooshz_tab_seen_v1:${tab("a")}`]: "1",
        [`swooshz_quote_session_v2:${tab("b")}`]: copy("next"), [`swooshz_workspace_view_v2:${tab("b")}`]: copy("next"),
        [`swooshz_auth_recovery_v2:${tab("b")}`]: "1", [`swooshz_tab_seen_v1:${tab("b")}`]: "1",
        // Cut short: its person is still named, or nobody is.
        [`swooshz_quote_session_v2:${tab("c")}`]: copy("next").slice(0, -9), [`swooshz_quote_session_v2:${tab("d")}`]: '{"version":1,"custo',
        swooshz_other_app: "kept",
      });
      tabs({ localStorage }).removeRecords(keepScope);
      return Object.keys(localStorage.snapshot()).map((key) => key.replace(/:(.).*$/, ":$1")).sort();
    };
    tabs({ get localStorage() { throw new Error("Synthetic: the browser refuses its storage"); } }).removeRecords("next");
    return { signedOut: left(""), next: left("next") };
  },

  // #209 row 36: what each window hears when another signs out and one opens, and a browser without the channel.
  windowsTellEachOther() {
    const channels = [];
    class BroadcastChannel {
      constructor() { channels.push(this); }
      postMessage(data) { channels.filter((other) => other !== this).forEach((other) => other.onmessage?.({ data })); }
    }
    const windowOf = (window) => new Function("window", `
      const TAB_CHANNEL_NAME = "synthetic";
      ${extract("BrowserTabRecovery")}
      const heard = [];
      const tab = new BrowserTabRecovery({ recordKeys: [], legacyKeys: {}, quoteRecordKey: "", onSignIn: (scope) => heard.push(["in", scope]), onSignOut: (scope) => heard.push(["out", scope]), windowRef: window });
      tab.answerProbes();
      return { tab, heard };
    `)(window);
    const [one, two, without] = [windowOf({ BroadcastChannel }), windowOf({ BroadcastChannel }), windowOf({})];
    [one, without].forEach(({ tab }) => { tab.announceSignOut("first"); tab.announceSignIn("next"); });
    return { one: one.heard, two: two.heard, without: without.heard };
  },

  // PR 522 G2d L8: the boot sign-in check answers from the stored-file scope list and reads no file while it has one.
  fileScopes() {
    const localStorage = syntheticStorage();
    const window = { localStorage };
    let reads = 0;
    // The stored files' scopes, as the store holds them: what the check reads when it has no list.
    const stored = new Set(["scope-old"]);
    const run = new Function("window", "readStoredScopes", `
      ${constant("SESSION_FILE_SCOPES_STORAGE_KEY")}
      ${extract("SessionFileScopes")}
      return new SessionFileScopes({ storageKey: SESSION_FILE_SCOPES_STORAGE_KEY, readStoredScopes, windowRef: window });
    `);
    let duringRead = null;
    const scopes = run(window, async () => { reads += 1; const found = new Set(stored); duringRead?.(); return found; });
    // A file write: persistSessionFiles lists its sign-in, then writes.
    const write = (scope) => { scopes.note(scope); stored.add(scope); return null; };
    return (async () => {
      const steps = [];
      const step = async (name, body) => steps.push({ name, value: await body(), reads, list: localStorage.snapshot() });
      // An earlier build's store: no list, so the check reads the files' scopes once and writes the list.
      await step("first boot, another sign-in's file", () => scopes.holdsOtherScope("scope-new"));
      await step("next boot", () => scopes.holdsOtherScope("scope-new"));
      // Every file removed (Logout, another sign-in): the list goes; a write then adds to no list.
      await step("purge", () => { scopes.forget(); stored.clear(); return null; });
      await step("write with no list", () => write("scope-new"));
      await step("boot after purge", () => scopes.holdsOtherScope("scope-new"));
      await step("own write", () => write("scope-new"));
      await step("boot, own files only", () => scopes.holdsOtherScope("scope-new"));
      await step("another sign-in writes", () => write("scope-other"));
      await step("boot, another sign-in's file", () => scopes.holdsOtherScope("scope-new"));
      // Another tab of the same sign-in stores a file while a boot with no list is still reading the files.
      await step("second purge", () => { scopes.forget(); stored.clear(); return null; });
      duringRead = () => write("scope-new");
      await step("boot, a file written during its read", () => scopes.holdsOtherScope("scope-new"));
      duringRead = null;
      await step("next sign-in's boot", () => scopes.holdsOtherScope("scope-later"));
      return steps;
    })();
  },

  // PR 554 G2 L2: a list that cannot be written (storage full) is dropped, so the next boot reads the stored files.
  fileScopesRefusedWrite() {
    const localStorage = syntheticStorage({ [constant("SESSION_FILE_SCOPES_STORAGE_KEY").match(/"(.+)"/)[1]]: JSON.stringify(["scope-a"]) });
    const setItem = localStorage.setItem;
    localStorage.setItem = () => { throw new Error("QuotaExceededError"); };
    let reads = 0;
    const run = new Function("window", "readStoredScopes", `
      ${constant("SESSION_FILE_SCOPES_STORAGE_KEY")}
      ${extract("SessionFileScopes")}
      return new SessionFileScopes({ storageKey: SESSION_FILE_SCOPES_STORAGE_KEY, readStoredScopes, windowRef: window });
    `);
    const scopes = run({ localStorage }, async () => { reads += 1; return new Set(["scope-a", "scope-b"]); });
    return (async () => {
      scopes.note("scope-b");
      const listAfterWrite = localStorage.snapshot();
      const whileFull = await scopes.holdsOtherScope("scope-a");
      const readsWhileFull = reads;
      localStorage.setItem = setItem;
      return { listAfterWrite, whileFull, readsWhileFull, nextBoot: await scopes.holdsOtherScope("scope-a"), reads, list: localStorage.snapshot() };
    })();
  },

  // PR 554 G2 H1: whether a save may send its file list while the draft names files this page has no content for.
  async unloadedFiles() {
    const file = (key, content = "") => ({ name: `${key}.png`, session_file_key: key, data_url: content && `data:image/png;base64,${content}` });
    const run = new Function("state", "shown", `
      const sessionFileRecordsFromDraft = () => [...state.images, state.headerLogo].filter((entry) => entry?.data_url);
      const normalizedContentFingerprint = (value) => String(value || "");
      const contentFingerprintFromDataUrl = async (value) => "fingerprint of " + value;
      const renderFiles = () => shown.push("files");
      const renderHeaderLogoPreview = () => shown.push("logo");
      const syncControlStates = () => shown.push("controls");
      ${[...DESIGN_RULES, "isPlainObject", "dashboardDraftImageFileFieldsMatch", "dashboardDraftImagePayloadMatches", "safeQuoteSessionId", "referenceFileHasPayload", "ensureContentFingerprint", "DraftFileContents"].map(extract).join("\n")}
      return new DraftFileContents();
    `);
    const page = (fields = {}) => {
      const state = { quoteSessionId: "quote-synthetic-1", pricingDraftVersion: "a".repeat(64), images: [file("image-1")], headerLogo: file("logo-1", "AA=="), ...fields };
      const shown = [];
      return { state, shown, contents: run(state, shown) };
    };
    const held = (fields, serverKeys, sessionId = "quote-synthetic-1") => {
      const { contents } = page(fields);
      if (serverKeys !== undefined) contents.noteServerFiles(sessionId, serverKeys && serverKeys.map((key) => file(key, "AA==")));
      return contents.holdsBackList();
    };
    const everyFile = { images: [file("image-1", "AA==")] };
    const results = {
      everyFileLoaded: held(everyFile),
      noFiles: held({ images: [], headerLogo: null }),
      imageNotLoaded: held({}),
      logoNotLoaded: held({ ...everyFile, headerLogo: file("logo-1") }),
      serverHoldsIt: held({}, ["image-1", "logo-1"]),
      serverLacksIt: held({}, ["logo-1"]),
      serverNotAsked: held({}, null),
      serverAnsweredForAnotherQuote: held({}, ["logo-1"], "quote-synthetic-2"),
      serverListsAFileUnderAnotherKey: held({}, ["logo-1", "older-key"]),
      neverSaved: held({ pricingDraftVersion: "create" }),
    };
    // The server's answer gives the content; the file keeps its own name and key, and the page shows it.
    const loading = page({ headerLogo: file("logo-1") });
    await loading.contents.takeServerFiles({ session_id: "quote-synthetic-1", draft_files: [file("image-1", "AQ=="), file("logo-1", "Ag=="), file("other", "Aw==")] }, "quote-synthetic-1");
    results.loaded = { images: loading.state.images, logo: loading.state.headerLogo, shown: loading.shown, holdsBack: loading.contents.holdsBackList() };
    const complete = page(everyFile);
    await complete.contents.load([file("image-1", "AQ==")]);
    results.loadedContentStays = { image: complete.state.images[0].data_url, shown: complete.shown };
    return results;
  },

  // PR 554 G2 M2: what a save sends of the files, run on the page's own save queue with a synthetic server that keeps
  // the last list it was sent. One reference file is not loaded; the logo is.
  async savedFileLists() {
    const file = (key, content = "") => ({ name: `${key}.png`, type: "image/png", size: 1, content_fingerprint: `sha256:${key}`,
      session_file_key: key, data_url: content && `data:image/png;base64,${content}` });
    const settle = () => new Promise((resolve) => setImmediate(resolve));
    const page = () => {
      const version = (count) => count.toString(16).padStart(64, "0");
      const state = { quoteSessionId: "quote-synthetic-1", pricingDraftVersion: version(1), basisConfirmed: false, outputRows: [], quoteSessions: [],
        images: [file("image-1")], headerLogo: file("logo-1", "AA=="), title: "first" };
      const server = { files: ["image-1", "logo-1"], lists: [], reads: 0, answers: true, held: null, saves: 1 };
      const run = new Function("state", "server", "version", `
        let browserRecoveryEpoch = 0, quoteSessionDraftSaveTimer = null, quoteSessionInitialSavePromise = null, quoteSessionDraftSavePromise = null;
        let quoteSessionConfirmedDraftSessionId = "", quoteSessionConfirmedDraftKey = "";
        let recoveryAcknowledgedDraft = { sessionId: "", version: "", fingerprint: "", draft: "" };
        const window = { setTimeout() {}, clearTimeout() {} }, QUOTE_COMMERCIAL_REVIEW_STATUS = "REVIEW_REQUIRED";
        const normalizedContentFingerprint = (value) => String(value || "");
        const contentFingerprintFromDataUrl = async (value) => "fingerprint of " + value;
        const [renderFiles, renderHeaderLogoPreview, syncControlStates, saveSessionState, commitActiveOutputEditor, transitionGenerationContext,
          mergeDashboardQuoteSession, recordSavedExclusions] = Array(8).fill(() => {});
        const quoteSessionDraftStateCanSave = () => true, quoteHasRows = () => true;
        const collectQuoteDetails = () => ({});
        const selectedPreset = () => null, currentPricingReference = () => null, currentProfile = () => null;
        const quoteSessionHasFreshOutputExports = () => false, generationProfileIdForPayload = () => "", dashboardCommercialsFromState = () => ({});
        const currentGenerationContext = () => ({ session_id: state.quoteSessionId, run_id: "" });
        const validPricingLedgerReceipt = () => true, unchangedDraftLedgerMatches = () => true;
        const ensureClientQuoteSessionId = () => state.quoteSessionId;
        const refuseQuoteSessionSave = () => null, refusedQuoteSave = { clear() {}, noteFiles() {}, say() {} }, ownQuoteSaves = { page: "page-1", send: () => ({ headers: {} }), answered() {}, accepted() {}, copyWritten() {}, restore() {}, coversRestoredCopy() {}, forget() {}, unanswered: () => null, changeIsUnheard: () => false }, quoteSavePace = new (${quoteSavePaceSource})();
        const quoteBasisIsTooLong = () => false, quoteSaveConflict = {};
        const currentQuoteSessionDraftState = () => ({ title: state.title, images: state.images.map((image) => image.session_file_key), logo: state.headerLogo?.session_file_key || "", ...state.rows });
        const sessionFileRecordsFromDraft = () => [...state.images, state.headerLogo].filter((entry) => entry?.data_url).map((entry) => ({ ...entry }));
        const getJson = async () => {
          server.reads += 1;
          return server.answers ? { ok: true, status: 200, data: { quote_session: { session_id: state.quoteSessionId, draft_files: server.files.map((key) => ({ session_file_key: key, data_url: "data:image/png;base64,Ag==" })) } } }
            : { ok: false, status: 503, data: {} };
        };
        const postJson = async (_url, payload) => {
          server.lists.push(payload.draft_files ? payload.draft_files.map((entry) => entry.session_file_key) : null);
          if (server.held) await server.held;
          if (payload.draft_files) server.files = payload.draft_files.map((entry) => entry.session_file_key);
          server.saves += 1;
          return { ok: true, data: { status: "saved", quote_session: { session_id: payload.session_id, draft_version: version(server.saves), pricing_ledger: { rows: {} } } } };
        };
        ${[...DESIGN_RULES, "isPlainObject", "dashboardDraftImageFileFieldsMatch", "dashboardDraftImagePayloadMatches", "safeQuoteSessionId", "validQuoteDraftVersion", "referenceFileHasPayload", "ensureContentFingerprint", "DraftFileContents",
          "recoveryDraftFingerprint", "recoveryDraftValueFingerprint", "setRecoveryAcknowledgedDraft", "rememberRecoveryAcknowledgedDraft", "forgetRecoveryAcknowledgedDraft",
          "quoteSessionDraftComparisonKey", "rememberConfirmedQuoteSessionDraft", "rememberSavedDraftAsAcknowledged", "rememberPricingSelectionAcknowledgement", "confirmServerLoadedQuoteSessionDraft",
          "quoteCommercialReviewRequired", "recoveryAcknowledgement", "draftApartFromPricingReview", "onlyPricingReviewChangedDraft",
          "quoteSessionDraftIsConfirmed", "currentQuoteSessionIsRestoredFromDashboard", "currentQuoteSessionPayload",
          "saveCurrentQuoteSession", "clearQuoteSessionDraftSaveTimer", "ensureQuoteSession", "openBoxHoldsSave", "saveQuoteSessionDraftState"].map(extract).join("\n")}
        const draftFileContents = new DraftFileContents();
        const filesAreConfirmed = () => draftFileContents.listIsConfirmed(state.quoteSessionId, sessionFileRecordsFromDraft());
        // A price confirmed for a line saves the draft without its files.
        const confirmPrice = () => {
          rememberPricingSelectionAcknowledgement({ session: { session_id: state.quoteSessionId, draft_version: version(99), pricing_ledger: { rows: {} } } }, "draft");
          return recoveryAcknowledgedDraft.sessionId !== "";
        };
        return { draftFileContents, saveQuoteSessionDraftState, ensureQuoteSession, confirmServerLoadedQuoteSessionDraft, filesAreConfirmed, confirmPrice };
      `);
      const app = run(state, server, version);
      app.draftFileContents.noteServerFiles(state.quoteSessionId, null);
      return { state, server, app };
    };
    const results = {};

    // A generation's save waits behind another one. It read the files before the lost one was loaded; by its turn the
    // list may be sent, and what it read then is not the whole list.
    const queued = page();
    queued.server.answers = false;
    let release;
    queued.server.held = new Promise((resolve) => { release = resolve; });
    const first = queued.app.saveQuoteSessionDraftState();
    await settle();
    queued.state.title = "second";
    const second = queued.app.ensureQuoteSession({ synchronizeDraft: true });
    await settle();
    await queued.app.draftFileContents.load([file("image-1", "AQ==")]);
    release();
    await first;
    await second;
    results.queued = { lists: queued.server.lists, files: queued.server.files, confirmed: queued.app.filesAreConfirmed() };

    // The same draft is saved once while its list is held back, and the list is sent once it can be.
    const unanswered = page();
    unanswered.server.answers = false;
    for (let count = 0; count < 2; count += 1) await unanswered.app.ensureQuoteSession({ synchronizeDraft: true });
    const listsWhileHeld = [...unanswered.server.lists];
    const confirmedWhileHeld = unanswered.app.filesAreConfirmed();
    unanswered.server.answers = true;
    await unanswered.app.saveQuoteSessionDraftState();
    await unanswered.app.saveQuoteSessionDraftState();
    results.unanswered = { listsWhileHeld, confirmedWhileHeld, lists: unanswered.server.lists, files: unanswered.server.files,
      confirmed: unanswered.app.filesAreConfirmed(), reads: unanswered.server.reads };

    // The quote is opened again and the server lists another file than the one this page saved before: not saved.
    const reopened = page();
    reopened.state.images = [file("image-1", "AQ==")];
    await reopened.app.saveQuoteSessionDraftState();
    const confirmedBySave = reopened.app.filesAreConfirmed();
    reopened.app.draftFileContents.noteServerFiles(reopened.state.quoteSessionId, [file("other-file", "Aw=="), file("logo-1", "AA==")]);
    reopened.app.confirmServerLoadedQuoteSessionDraft(reopened.state.quoteSessionId);
    results.reopened = { confirmedBySave, confirmedByOtherList: reopened.app.filesAreConfirmed() };

    // The copy counts as saved after a price was confirmed, except while a file added meanwhile is owed.
    const priced = page();
    const countsAsSaved = priced.app.confirmPrice();
    priced.state.images.push(file("image-2", "AQ=="));
    results.priced = { countsAsSaved, withAFileOwed: priced.app.confirmPrice() };

    // #250: a pricing review ends a row's price. That alone is not sent; a price staff type is, and so is a file they add.
    const row = (fields) => ({ lineItems: [{ id: "carpet", ...fields }] });
    const review = { quoteCommercialReview: { status: "REVIEW_REQUIRED" } };
    const reviewed = async (change) => {
      const quote = page();
      await quote.app.draftFileContents.load([file("image-1", "AQ==")]);
      quote.state.rows = row({ amount: 10, pricing_authority: { variant: "catalog" } });
      await quote.app.saveQuoteSessionDraftState();
      Object.assign(quote.state, review, { rows: { ...row({ amount: null, pricing_authority: { variant: "historical" }, unit_price: "" }), ...review } });
      change(quote.state);
      const before = quote.server.lists.length;
      await quote.app.saveQuoteSessionDraftState();
      return quote.server.lists.length - before;
    };
    results.reviewed = {
      reviewAlone: await reviewed(() => {}),
      typedPrice: await reviewed((state) => { state.rows.lineItems[0].unit_price = "12"; }),
      addedFile: await reviewed((state) => { state.images.push(file("image-2", "AQ==")); }),
    };
    return results;
  },

  // PR 554 G2 M2: a list held back is owed only when staff changed a file since the page last knew the server's files.
  owedFileList() {
    const file = (key, content = "") => ({ name: `${key}.png`, session_file_key: key, data_url: content && `data:image/png;base64,${content}` });
    const run = new Function("state", `
      const normalizedContentFingerprint = (value) => String(value || "");
      const sessionFileRecordsFromDraft = () => [...state.images, state.headerLogo].filter((entry) => entry?.data_url);
      ${[...DESIGN_RULES, "safeQuoteSessionId", "referenceFileHasPayload", "DraftFileContents"].map(extract).join("\n")}
      return new DraftFileContents();
    `);
    const owed = (change, refreshed = () => {}) => {
      const state = { quoteSessionId: "quote-synthetic-1", pricingDraftVersion: "a".repeat(64), images: [file("image-1"), file("image-2")], headerLogo: file("logo-1", "AA==") };
      const contents = run(state);
      contents.noteServerFiles(state.quoteSessionId, null);
      refreshed(contents);
      change(state, contents);
      return contents.listIsOwed();
    };
    return {
      unchanged: owed(() => {}),
      added: owed((state) => { state.images.push(file("image-3", "AQ==")); }),
      removedBesideALostOne: owed((state) => { state.images.shift(); }),
      logoReplaced: owed((state) => { state.headerLogo = { name: "new-logo.png", data_url: "data:image/png;base64,Ag==" }; }),
      // This tab's copy came back with a change the server lacks: it may be a file, so it is owed until a list is sent.
      refreshedWithAChange: owed(() => {}, (contents) => contents.noteUnsavedCopy()),
      // Nothing holds the list back, so the next save sends it; until then it is owed.
      everyLostFileRemoved: owed((state) => { state.images = [file("image-3", "AQ==")]; }),
      // Everything is loaded and only the last file in the list goes: the rest is the same as what the server holds.
      onlyTheLogoRemoved: owed((state) => {
        state.images = [file("image-1", "AQ=="), file("image-2", "Ag==")];
        state.headerLogo = null;
      }, (contents) => contents.noteServerFiles("quote-synthetic-1", ["image-1", "image-2", "logo-1"].map((key) => file(key, "AA==")))),
      serverSaysTheSame: owed(() => {}, (contents) => contents.noteServerFiles("quote-synthetic-1", ["image-1", "image-2", "logo-1"].map((key) => file(key, "AA==")))),
      sent: owed((state, contents) => {
        state.images = [file("image-3", "AQ==")];
        contents.noteServerFiles("quote-synthetic-1", [file("image-3", "AQ=="), file("logo-1", "AA==")]);
      }),
      // The answer confirms the list that was sent, not the files the page has by then.
      changedWhileSent: owed((state, contents) => {
        state.images = [file("image-3", "AQ=="), file("image-4", "Ag==")];
        contents.noteServerFiles("quote-synthetic-1", [file("image-3", "AQ=="), file("logo-1", "AA==")]);
      }),
      // Neither the page nor the server has the content of image-1 and image-2: there is nothing to send.
      lostEverywhere: owed(() => {}, (contents) => contents.noteServerFiles("quote-synthetic-1", [file("logo-1", "AA==")])),
    };
  },

  // PR 568 G2 H1, M1, L1: what the page takes from each answer to its read before a save. Staff added image-2 beside the
  // image-1 that is not loaded, so the list is owed until the server tells what it holds.
  async readBeforeASave() {
    const file = (key, content = "") => ({ name: `${key}.png`, type: "image/png", session_file_key: key, data_url: content && `data:image/png;base64,${content}` });
    const run = new Function("state", "server", "timers", `
      const sessionFileRecordsFromDraft = () => [...state.images, state.headerLogo].filter((entry) => entry?.data_url);
      const window = { setTimeout: (body) => timers.push(body), clearTimeout() {} };
      const normalizedContentFingerprint = (value) => String(value || "");
      const contentFingerprintFromDataUrl = async (value) => "fingerprint of " + value;
      const [renderFiles, renderHeaderLogoPreview, syncControlStates] = Array(3).fill(() => {});
      const getJson = (_url, options) => { server.reads += 1; server.limited = options.signal instanceof AbortSignal; return server.answer; };
      ${[...DESIGN_RULES, "isPlainObject", "dashboardDraftImageFileFieldsMatch", "dashboardDraftImagePayloadMatches", "safeQuoteSessionId", "referenceFileHasPayload", "ensureContentFingerprint", "DraftFileContents"].map(extract).join("\n")}
      const appIsBusy = () => Boolean(server.busy);
      const queueQuoteSessionDraftStateSave = () => { server.savesStarted += 1; };
      const uploadCards = { mark() {} };
      // The app's own wiring, with the app's own rule for a late answer.
      ${extract("draftFileContents")}
      return draftFileContents;
    `);
    const id = "quote-synthetic-1";
    const page = () => {
      const state = { quoteSessionId: id, pricingDraftVersion: "a".repeat(64), activeAppView: "quote", images: [file("image-1")], headerLogo: file("logo-1", "AA==") };
      const server = { reads: 0, answer: null, savesStarted: 0 };
      const timers = [];
      const contents = run(state, server, timers);
      contents.noteServerFiles(id, null);
      state.images.push(file("image-2", "AQ=="));
      return { state, server, timers, contents };
    };
    const whole = { ok: true, status: 200, data: { quote_session: { session_id: id, draft_files: [file("image-1", "Ag=="), file("logo-1", "AA==")] } } };
    const after = async (answer) => {
      const { state, server, contents } = page();
      server.answer = Promise.resolve(answer);
      await contents.loadBeforeSave();
      const seen = { held: contents.holdsBackList(), owed: contents.listIsOwed(), loaded: Boolean(state.images[0].data_url), copyMay: await contents.loadFromServer() };
      // The server then answers in full: the list goes, and no later save asks again.
      server.answer = Promise.resolve(whole);
      const asked = server.reads;
      for (let count = 0; count < 3; count += 1) await contents.loadBeforeSave();
      return { ...seen, limited: server.limited, askedAgain: server.reads - asked, heldAtEnd: contents.holdsBackList() };
    };
    const session = whole.data.quote_session;
    const results = {
      whole: await after(whole),
      appsNotFound: await after({ ok: false, status: 404, data: { error: "Not found" } }),
      proxysNotFound: await after({ ok: false, status: 404, data: { status: "failed", response_parse_failed: true } }),
      otherNotFound: await after({ ok: false, status: 404, data: { message: "Not found" } }),
      unavailable: await after({ ok: false, status: 503, data: {} }),
      unreachable: await after({ ok: false, data: { fetch_failed: true } }),
      cutOff: await after({ ok: true, status: 200, data: { status: "failed", response_parse_failed: true } }),
      noList: await after({ ok: true, status: 200, data: { quote_session: { session_id: id } } }),
      withoutContent: await after({ ok: true, status: 200, data: { quote_session: { ...session, draft_files: [file("image-1"), file("logo-1", "AA==")] } } }),
      otherQuote: await after({ ok: true, status: 200, data: { quote_session: { session_id: "quote-synthetic-2", draft_files: [] } } }),
    };
    // The server lacks image-1: that is known after one answer, so later saves do not ask, and the list may go.
    const lacking = page();
    lacking.server.answer = Promise.resolve({ ok: true, status: 200, data: { quote_session: { session_id: id, draft_files: [file("removed", "Aw=="), file("logo-1", "AA==")] } } });
    for (let count = 0; count < 3; count += 1) await lacking.contents.loadBeforeSave();
    results.lacking = { reads: lacking.server.reads, held: lacking.contents.holdsBackList(), contents: lacking.state.images.map((image) => image.data_url) };
    // An answer that does not come in time: the save goes on, later saves share the read, and the late answer is used.
    const late = page();
    let answer;
    late.server.answer = new Promise((resolve) => { answer = resolve; });
    const saves = [late.contents.loadBeforeSave(), late.contents.loadBeforeSave()];
    late.timers.forEach((expire) => expire());
    await Promise.all([...saves, late.contents.loadBeforeSave()]);
    results.late = { reads: late.server.reads, owedMeanwhile: late.contents.listIsOwed() };
    const done = late.contents.loadFromServer();
    answer(whole);
    results.late.answered = await done;
    results.late.heldAtEnd = late.contents.holdsBackList();
    results.late.savesStarted = late.server.savesStarted;
    // PR 568 G2 L10: no save starts by itself in the middle of a running step; the change stays owed until the next one.
    const busy = page();
    busy.server.answer = new Promise((resolve) => { answer = resolve; });
    const save = busy.contents.loadBeforeSave();
    busy.timers.forEach((expire) => expire());
    await save;
    busy.server.busy = true;
    const read = busy.contents.loadFromServer();
    answer(whole);
    results.lateWhileBusy = { answered: await read, savesStarted: busy.server.savesStarted, owed: busy.contents.listIsOwed() };
    // The list was saved while a read was still running: its answer is older than that list and changes nothing.
    const outdated = page();
    let older;
    outdated.server.answer = new Promise((resolve) => { older = resolve; });
    const reading = outdated.contents.loadFromServer();
    outdated.contents.noteServerFiles(id, [file("image-2", "AQ=="), file("logo-1", "AA==")]);
    older(whole);
    results.outdated = { used: await reading, held: outdated.contents.holdsBackList() };
    return results;
  },

  // #209 rows 24 and 34, on a made-up clock with the app's own limits: the server never answers the read of the quote's
  // files. How long "Save as a new quote" and a save wait, what a press asks after that, and when staff are told.
  // A quote opened before its pictures' contents (#429): when it may, and what the read behind it does.
  async picturesFollow() {
    const key = "quote-synthetic-1";
    const awake = setInterval(() => {}, 1000); // a limit alone does not keep Node running
    const picture = (name, extra = {}) => ({ session_file_key: name, name: `${name}.png`, type: "image/png", size: 5, ...extra });
    const run = new Function("state", "server", "normalizedContentFingerprint", `
      const window = globalThis;
      const contentFingerprintFromDataUrl = async (value) => { server.onFingerprint?.(); return "fingerprint of " + value; };
      const persistSessionFiles = async (files) => { server.persisted = files.length; };
      const sessionFileRecordsFromDraft = () => state.images.filter((image) => image.data_url);
      const [renderFiles, renderHeaderLogoPreview, syncControlStates] = [() => { server.drawn += 1; }, () => {}, () => {}];
      const getJson = (_url, { signal }) => { server.reads += 1; return server.answer(signal); };
      ${[...DESIGN_RULES, "isPlainObject", "dashboardDraftImageFileFieldsMatch", "dashboardDraftImagePayloadMatches", "safeQuoteSessionId", "referenceFileHasPayload", "ensureContentFingerprint", "fingerprintedServerFiles", "DraftFileContents"].map(extract).join("\n")}
      return new DraftFileContents({ saveWaitMs: 200, readLimitMs: 10, askAgainMs: 1, onLateAnswer: () => { server.sent += 1; }, ...server.waits });
    `);
    const marked = (name, extra) => picture(name, { content_fingerprint: `mark of ${name}`, ...extra });
    const open = (answer, waits = {}) => {
      const state = { quoteSessionId: key, pricingDraftVersion: "a".repeat(64), images: [marked("a"), marked("b")], headerLogo: null };
      const server = { reads: 0, drawn: 0, sent: 0, answer, waits };
      const contents = run(state, server, (value) => String(value || ""));
      contents.noteServerFiles(key, [picture("a"), picture("b")]);
      contents.followPictures(key);
      return { state, server, contents, done: contents.following.done };
    };
    const { contents: rule } = open(() => new Promise(() => {}));
    const logo = { session_file_key: "logo", file_role: "quote_company_logo", type: "image/png", size: 1, data_url: "logo" };
    const may = (images, files) => rule.picturesMayFollow({ draft_state: { images }, draft_files: files });
    const two = [marked("a"), marked("b")];
    const mayFollow = {
      same: may(two, [picture("a"), picture("b"), logo]),
      "sent whole": may([], [picture("a", { data_url: "a" })]),
      "no file list": may(two, null),
      "another order": may(two, [picture("b"), picture("a")]),
      "one the draft does not name": may(two, [picture("a"), picture("b"), picture("c")]),
      "one the server lacks": may(two, [picture("a")]),
      "another size": may(two, [picture("a"), picture("b", { size: 6 })]),
      "another type": may(two, [picture("a"), picture("b", { type: "image/jpeg" })]),
      "no fingerprint": may([marked("a"), picture("b")], [picture("a"), picture("b")]),
      "no key": may([marked(""), marked("b")], [picture(""), picture("b")]),
      "one key twice": may([marked("a"), marked("a")], [picture("a"), picture("a")]),
    };
    const whole = (names) => ({ ok: true, status: 200, data: { quote_session: { session_id: key, draft_files: names.map((name) => picture(name, { data_url: name })) } } });
    const stopped = (signal) => new Promise((resolve) => signal.addEventListener("abort", () => resolve({ ok: false, data: { fetch_failed: true } })));
    const seen = async ({ state, server, contents, done }) => {
      const coming = contents.picturesAreComing();
      await done;
      return { coming, reads: server.reads, loaded: state.images.map((image) => image.data_url || ""), owed: contents.listIsOwed(), still: contents.picturesAreComing(), persisted: server.persisted, drawn: server.drawn > 0 };
    };
    const failOnce = (failed) => { let count = 0; return (signal) => ((count += 1) === 1 ? failed(signal) : Promise.resolve(whole(["a", "b"]))); };
    // A read that ran into its limit: the save that wanted a file added meanwhile has gone on without it.
    const limited = open(failOnce(stopped), { saveWaitMs: 2 });
    limited.state.images.push(marked("c", { data_url: "c" }));
    await limited.contents.loadBeforeSave();
    await limited.done;
    const sentAfterLimit = { owed: limited.contents.listIsOwed(), sent: limited.server.sent, heldBack: limited.contents.holdsBackList() };
    const endless = open(() => new Promise(() => {}));
    const waitEnds = await Promise.race([endless.contents.picturesHere().then(() => true), new Promise((resolve) => { setTimeout(resolve, 2000, false); })]);
    let reads = 0;
    const slow = open((signal) => ((reads += 1) < 3 ? stopped(signal) : Promise.resolve(whole(["a", "b"]))));
    // A save with nothing owed does not wait for the pictures; one with a file change does.
    let release;
    const waiting = open(() => new Promise((resolve) => { release = () => resolve(whole(["a", "b"])); }));
    let saved = false;
    let went = false;
    waiting.contents.loadBeforeSave().then(() => { went = true; });
    await new Promise((resolve) => setImmediate(resolve));
    const atOnce = went;
    waiting.state.images.push(marked("c", { data_url: "c" }));
    const owedSave = waiting.contents.loadBeforeSave().then(() => { saved = true; });
    await Promise.resolve();
    const waitsForOwed = !saved;
    release();
    await owedSave;
    // Each picture gets the fingerprint of the contents that came, whatever the draft said of it.
    const own = open(async () => whole(["a", "b"]));
    await own.done;
    const prints = own.state.images.map((image) => image.content_fingerprint);
    // Another quote opened while the fingerprints are worked out: this one's answer changes nothing.
    const left = open(async () => whole(["a", "b"]));
    left.server.onFingerprint = () => left.contents.noteServerFiles("quote-synthetic-2", [picture("a"), picture("b")]);
    await left.done;
    const leftMeanwhile = { loaded: left.state.images.map((image) => image.data_url || ""), persisted: left.server.persisted, holds: left.contents.server.sessionId };
    const results = { sentAfterLimit, waitEnds, lostOnce: await seen(open(failOnce(async () => ({ ok: false, data: { fetch_failed: true } })))), mayFollow, atOnce, waitsForOwed, prints, leftMeanwhile,
      read: await seen(open(async () => whole(["a", "b"]))),
      slow: await seen(slow),
      never: await seen(open(stopped)),
      refused: await seen(open(async () => ({ ok: false, status: 503, data: {} }))),
      removedElsewhere: await seen(open(async () => whole(["b"]))),
      addedElsewhere: await seen(open(async () => whole(["a", "b", "c"]))) };
    clearInterval(awake);
    return results;
  },

  async stalledRead() {
    const file = (key, content = "") => ({ name: `${key}.png`, type: "image/png", session_file_key: key, data_url: content && `data:image/png;base64,${content}` });
    const id = "quote-synthetic-1";
    const run = new Function("state", "server", "window", "Date", "AbortSignal", `
      const sessionFileRecordsFromDraft = () => [...state.images, state.headerLogo].filter((entry) => entry?.data_url);
      const normalizedContentFingerprint = (value) => String(value || "");
      const contentFingerprintFromDataUrl = async (value) => "fingerprint of " + value;
      const [renderFiles, renderHeaderLogoPreview, syncControlStates] = Array(3).fill(() => {});
      const getJson = (_url, { signal }) => server.read(signal);
      ${[...DESIGN_RULES, "isPlainObject", "dashboardDraftImageFileFieldsMatch", "dashboardDraftImagePayloadMatches", "safeQuoteSessionId", "referenceFileHasPayload", "ensureContentFingerprint", "DraftFileContents"].map(extract).join("\n")}
      return new DraftFileContents({ onNoAnswer: () => server.told.push((Date.now() - server.start) / 1000) });
    `);
    const page = () => {
      let now = 1000000;
      let timers = [];
      const start = now;
      const setTimeout = (body, ms, ...args) => { const timer = { at: now + ms, run: () => body(...args) }; timers.push(timer); return timer; };
      const settle = async () => { for (let turn = 0; turn < 5; turn += 1) await new Promise((resolve) => setImmediate(resolve)); };
      const pass = async (seconds) => {
        const end = now + seconds * 1000;
        for (;;) {
          await settle();
          const next = timers.filter((timer) => timer.at <= end).sort((a, b) => a.at - b.at)[0];
          if (!next) break;
          timers = timers.filter((timer) => timer !== next);
          now = next.at;
          next.run();
        }
        now = end;
      };
      const whole = { ok: true, status: 200, data: { quote_session: { session_id: id, draft_files: [file("image-1", "Ag=="), file("logo-1", "AA==")] } } };
      const server = { start, told: [], well: false, reads: [],
        read(signal) {
          this.reads.push([(now - start) / 1000, signal.limit / 1000]);
          return new Promise((resolve) => {
            if (this.well) resolve(whole);
            signal.stop = () => resolve({ ok: false, data: { fetch_failed: true } });
            this.answer = () => resolve(whole);
          });
        } };
      const AbortSignal = { timeout(limit) {
        const signal = { limit, aborted: false, stop() {} };
        setTimeout(() => { signal.aborted = true; signal.stop(); }, limit);
        return signal;
      } };
      const state = { quoteSessionId: id, pricingDraftVersion: "a".repeat(64), images: [file("image-1")], headerLogo: file("logo-1", "AA==") };
      const contents = run(state, server, { setTimeout, clearTimeout: (timer) => { timers = timers.filter((other) => other !== timer); } }, { now: () => now }, AbortSignal);
      contents.noteServerFiles(id, null);
      state.images.push(file("image-2", "AQ=="));
      // How many seconds a call takes by this clock, and what it gives.
      const timed = async (call, most = 600) => {
        const from = now;
        let done = null;
        call().then((value) => { done = { value, seconds: (now - from) / 1000 }; });
        for (let waited = 0; !done && waited <= most; waited += 1) await pass(waited ? 1 : 0);
        return done || { value: "still waiting", seconds: most };
      };
      return { contents, server, pass, timed };
    };
    const results = {};
    // Three reads run to their limits first, as saves ask for the files; then staff press "Save as a new quote".
    const slow = page();
    for (let count = 0; count < 3; count += 1) {
      await slow.timed(() => slow.contents.loadBeforeSave());
      while (slow.contents.reading) await slow.pass(1);
    }
    results.save = await slow.timed(() => slow.contents.loadBeforeSave());
    results.copy = await slow.timed(() => slow.contents.loadFromServer());
    // The server is well again: the next press is answered, though the stalled read still runs.
    slow.server.well = true;
    results.copyAgain = await slow.timed(() => slow.contents.loadFromServer());
    results.reads = slow.server.reads.map(([, limit]) => limit);
    // Every save asks again once the first read is a minute old, and two asking at once share one second read.
    const pressed = page();
    pressed.contents.slowReads = { sessionId: id, count: 3 };
    await pressed.timed(() => pressed.contents.loadBeforeSave());
    await pressed.pass(40);
    await pressed.timed(() => pressed.contents.loadBeforeSave());
    const early = pressed.server.reads.length;
    await pressed.pass(20);
    await Promise.all([pressed.timed(() => pressed.contents.loadBeforeSave()), pressed.contents.loadBeforeSave()]);
    results.asked = { early, afterAMinute: pressed.server.reads.length };
    // One change every 20 s, with the server away for this long and then well: how many seconds after that a save can
    // take the file list along.
    results.savedAfter = {};
    for (const away of [30, 90, 200, 440]) {
      const busy = page();
      const save = async () => { await Promise.all([busy.contents.loadBeforeSave(), busy.pass(20)]); };
      let seconds = 0;
      for (; seconds < away; seconds += 20) await save();
      busy.server.well = true;
      const from = seconds;
      while (busy.contents.holdsBackList() && seconds < 1200) { await save(); seconds += 20; }
      results.savedAfter[away] = seconds - from;
    }
    // The first read answers while something waits beside the second one, which never does: how long that then takes.
    results.eitherRead = {};
    for (const [name, call] of [["copy", "loadFromServer"], ["save", "loadBeforeSave"]]) {
      const both = page();
      both.contents.slowReads = { sessionId: id, count: 3 };
      await both.timed(() => both.contents.loadBeforeSave());
      const answerFirst = both.server.answer;
      await both.pass(60);
      const waited = both.timed(() => both.contents[call]());
      await both.pass(2);
      answerFirst();
      results.eitherRead[name] = { ...await waited, reads: both.server.reads.length, held: both.contents.holdsBackList(), told: both.server.told };
    }
    // Staff are told when the read of a save that went on without its files ends with no answer, and not when it is answered late.
    const unanswered = page();
    await unanswered.timed(() => unanswered.contents.loadBeforeSave());
    await unanswered.pass(60);
    const late = page();
    await late.timed(() => late.contents.loadBeforeSave());
    await late.pass(20);
    late.server.answer();
    await late.pass(60);
    results.told = { unanswered: unanswered.server.told, late: late.server.told, lateHeld: late.contents.holdsBackList() };
    return results;
  },

  // PR 568 G2 M1: the page's logo has no content on the page or the server, which still holds the one before it. A list
  // sent for another file keeps that one, until staff set or remove the logo.
  keptLogo() {
    const file = (key, content = "", role = "reference") => ({ name: `${key}.png`, session_file_key: key, file_role: role, data_url: content && `data:image/png;base64,${content}` });
    const logo = (key, content) => file(key, content, "quote_company_logo");
    const run = new Function("state", `
      const normalizedContentFingerprint = (value) => String(value || "");
      const sessionFileRecordsFromDraft = () => [...state.images, state.headerLogo].filter((entry) => entry?.data_url);
      ${[...DESIGN_RULES, "safeQuoteSessionId", "referenceFileHasPayload", "DraftFileContents"].map(extract).join("\n")}
      return new DraftFileContents();
    `);
    const sent = (change = () => {}, held = [file("image-1", "AQ=="), logo("old-logo", "AA==")]) => {
      const state = { quoteSessionId: "quote-synthetic-1", pricingDraftVersion: "a".repeat(64), images: [file("image-1", "AQ==")], headerLogo: logo("new-logo") };
      const contents = run(state);
      contents.noteServerFiles(state.quoteSessionId, held);
      change(state);
      const page = [...state.images, state.headerLogo].filter((entry) => entry?.data_url);
      return contents.holdsBackList() ? null : contents.listToSend(page).map((entry) => entry.session_file_key);
    };
    return {
      newLogoLost: sent(),
      logoSet: sent((state) => { state.headerLogo = logo("third-logo", "Ag=="); }),
      logoRemoved: sent((state) => { state.headerLogo = null; }),
      anotherQuote: sent((state) => { state.quoteSessionId = "quote-synthetic-2"; state.pricingDraftVersion = "create"; }),
      serverHasNone: sent(() => {}, [file("image-1", "AQ==")]),
    };
  },

  // PR 554 G2 L4: the earlier build's store answers after this tab's copy was cleared (a sign-out, New Quote). The files
  // read for that copy are not stored again. answersFirst is the ordinary boot.
  async earlierFilesAfterAClear() {
    const run = new Function("stored", "answer", `
      let browserRecoveryEpoch = 0;
      const currentBrowserRecoveryScope = () => "scope-a";
      const safeSessionJson = () => ({}), sessionFileKeysOfCopy = () => ["image-1"], sessionFileKeysNamedByCopies = () => new Set();
      const persistSessionFiles = async (files) => { stored.push(...files.map((file) => file.session_file_key)); };
      const clearStoredWork = async () => {}, state = {};
      const earlierSessionFiles = { read: () => answer, sweep: () => answer.then(() => false), remove: async () => {}, soon: (promise) => promise };
      ${["settleEarlierSessionFiles", "moveEarlierSessionFiles"].map(extract).join("\n")}
      return { settle: () => settleEarlierSessionFiles("scope-a"), clear() { browserRecoveryEpoch += 1; } };
    `);
    const storedWhen = async (cleared) => {
      const stored = [];
      let resolve;
      const tab = run(stored, new Promise((done) => { resolve = done; }));
      const settled = tab.settle();
      if (cleared) tab.clear();
      resolve([{ session_file_key: "image-1" }]);
      await settled;
      return stored;
    };
    return { answersFirst: await storedWhen(false), clearedFirst: await storedWhen(true) };
  },

  // PR 554 G2 H1: a draft naming two files of which the server holds the second: each keeps its own content or none.
  serverFilesByName(input) {
    const program = [...DESIGN_RULES, "normalizedContentFingerprint", "referenceFileHasPayload", "dashboardDraftImageFileFieldsMatch", "dashboardDraftImagePayloadMatches",
      "dashboardDraftLogoSessionFileKey", "dashboardDraftPayloadIsReferenceFile", "mergeDashboardDraftImagesWithAvailablePayloads"].map(extract).join("\n");
    return new Function("input", `${constant("MAX_REFERENCE_IMAGES")}\n${program}
      return mergeDashboardDraftImagesWithAvailablePayloads({ images: input.images }, input.files).images.map((image) => [image.name, image.data_url || ""]);`)(input);
  },

  // PR 522 G2 L4: a tick or X re-sorts the page's line items; the server keeps them in its order. The fingerprint takes
  // line items in Quote Basis line order, so only the order of line items counts as no change.
  draftFingerprints(input) {
    const program = ["isPlainObject", "recoveryDraftFingerprint",
      ...(source.includes("function recoveryDraftValueFingerprint(") ? ["recoveryDraftValueFingerprint"] : [])].map(extract).join("\n");
    const run = new Function("drafts", `${program}\nreturn Object.fromEntries(Object.entries(drafts).map(([name, draft]) => [name, recoveryDraftFingerprint(JSON.stringify(draft))]));`);
    return run(input);
  },

  // PR 522 G2 L4: the draft the server holds after a tick or X saved on its own, worked out from the acknowledged one.
  lineDecisionDraft(input) {
    const program = ["isPlainObject", "safeId", "normalizeBasisTag", "canonicalQuoteBasis", "quoteBasisFromSections",
      "standardServiceDecision", "lineDecisionServerDraft"].map(extract).join("\n");
    const run = new Function("acknowledgedKey", "payload", `
      ${["QUOTE_BASIS_LEGACY_ORDER", "QUOTE_BASIS_KEY_PATTERN", "QUOTE_BASIS_UNSAFE_KEYS"].map(constant).join("\n")}
      ${program}
      const fromKey = lineDecisionServerDraft(acknowledgedKey, payload);
      // A tick after a tick starts from the object the first one worked out; it is copied, never changed.
      const acknowledgedObject = JSON.parse(acknowledgedKey);
      const fromObject = lineDecisionServerDraft(acknowledgedObject, payload);
      return { draft: fromKey, sameFromObject: JSON.stringify(fromKey) === JSON.stringify(fromObject),
        acknowledgedUnchanged: JSON.stringify(acknowledgedObject) === JSON.stringify(JSON.parse(acknowledgedKey)) };
    `);
    return run(input.acknowledged, input.payload);
  },
};

(async () => {
  const [name, raw] = process.argv.slice(2);
  assert.ok(cases[name], `Unknown case ${name}`);
  const result = await cases[name](raw ? JSON.parse(raw) : undefined);
  process.stdout.write(JSON.stringify(result));
})().catch((error) => {
  process.stderr.write(String(error?.stack || error));
  process.exit(1);
});
