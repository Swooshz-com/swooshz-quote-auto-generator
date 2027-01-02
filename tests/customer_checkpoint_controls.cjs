// Synthetic DOM and transport adapters; navigation, checkpoint, selection,
// payload and save-acknowledgement handlers are extracted from production source.
const fs = require("fs");
const assert = require("assert");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
const digestValidatorSource = source.match(/^const PRICING_REFERENCE_DIGEST_RE = (.+);$/m);
assert.ok(digestValidatorSource, "Missing production pricing digest validator");
const PRICING_REFERENCE_DIGEST_RE = eval(digestValidatorSource[1]);
const whitespaceSource = source.match(/^const PRICING_AUTHORITY_WHITESPACE_RE = (.+);$/m);
assert.ok(whitespaceSource, "Missing production canonical whitespace expression");
const PRICING_AUTHORITY_WHITESPACE_RE = eval(whitespaceSource[1]);
const addedFieldsSource = source.match(/^const CUSTOMER_STEP_CHECKPOINT_ADDED_FIELDS = (.+);$/m);
assert.ok(addedFieldsSource, "Missing production Customer checkpoint added-field defaults");
const CUSTOMER_STEP_CHECKPOINT_ADDED_FIELDS = eval(addedFieldsSource[1]);
const knownDetailsField = 'known_details: String(elements.knownDetails?.value || "").slice(0, 2000),';
function extract(name) {
  const match = new RegExp(`(?:async )?function ${name}\\(`).exec(source);
  assert.ok(match, `Missing production function ${name}`);
  const start = match.index;
  const body = source.indexOf(") {", start) + 2;
  let depth = 0;
  for (let i = body; i < source.length; i++) {
    if (source[i] === "{") depth++;
    if (source[i] === "}" && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error(`Unclosed production function ${name}`);
}
const clone = value => JSON.parse(JSON.stringify(value));
const fixed = (name) => (0, eval)(`(${new RegExp(`^const ${name} = (.+);$`, "m").exec(source)[1]})`);
const [SIDE_PANEL_SEQUENCE, SIDE_PANEL_NAMES, ADD_FILES_FOR_STEP_REASON, ADD_FILES_FOR_ANALYSIS_REASON, AI_ANALYSIS_BLOCKED_TITLE, STEP_BLOCKED_TITLE, COMMERCIAL_DETAILS_REASON] =
  ["SIDE_PANEL_SEQUENCE", "SIDE_PANEL_NAMES", "ADD_FILES_FOR_STEP_REASON", "ADD_FILES_FOR_ANALYSIS_REASON", "AI_ANALYSIS_BLOCKED_TITLE", "STEP_BLOCKED_TITLE", "COMMERCIAL_DETAILS_REASON"].map(fixed);
const MAX_REFERENCE_IMAGES = 12;
const QUOTE_SESSION_STATE_VERSION = 1;
const QUOTE_COMMERCIAL_REVIEW_STATUS = "review_required";
const MISSING_PRICING_REFERENCES_MESSAGE = "No synthetic pricing references available";
const ANALYSIS_MODE_STANDARD = "standard";
const EMPTY_BASIS = {};
// These quotes have no Output rows, so none is held.
const HeldOutput = { besideOutput: (held) => held };
const rowsAtQuoteRate = (rows) => rows;
const PRICING_REFERENCE_SOURCES = new Set(["company", "local", "bundled"]);
const controls = [];
let state = {};
let saveMode = "success";
let activeOutputEditor = null;
let committedOutputCurrency = "";
let blockedEditorCommits = 0;
function commitOutputEditor(editor) {
  assert.strictEqual(editor, activeOutputEditor.editor);
  assert.strictEqual(editor.value, "1.005");
  blockedEditorCommits++;
  return "blocked";
}
let postCount = 0;
let releaseSave = null;
let checkpointRequestArrived = null;
let savedDraft = null;
let scope = "synthetic-scope";
let quoteSessionInitialSavePromise = null;
let browserRecoveryEpoch = 0;
let quoteSessionDraftSaveTimer = null;
let quoteSessionDraftSavePromise = null;
let quoteSessionConfirmedDraftSessionId = "";
let quoteSessionConfirmedDraftKey = "";
function node(value = "Synthetic") {
  return {value, textContent: "", hidden: false, disabled: false, title: "", attrs: {},
    dataset: {}, classList: {toggle() {}, add() {}, remove() {}}, focus() {}, blur() {},
    setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; },
    querySelector() { return node(); }};
}
const elements = new Proxy({}, {get(target, key) {return target[key] ||= node();}});
const rail = SIDE_PANEL_SEQUENCE.map(panel => ({...node(), dataset: {sidePanel: panel}}));
const document = {body: {dataset: {}}, querySelectorAll(selector) {
  return selector === "button[data-side-panel]" ? rail : [];
}};
const window = {setTimeout(callback) { callback(); }};
global.fetch = () => { throw new Error("Unexpected network/provider request"); };
function syncRichTextSources() {}
function collectQuoteDetails() {
  return {quote_date: elements.quoteDate.value, project_number: elements.projectNumber.value,
    client: {name: elements.clientName.value, attention: elements.clientAttention.value,
      title: elements.clientTitle.value, address: elements.clientAddress.value},
    project: {title: elements.projectTitle.value, show_name: elements.showName.value,
      known_details: String(elements.knownDetails?.value || "").slice(0, 2000)}};
}
assert.ok(extract("collectQuoteDetails").includes(knownDetailsField), "The Customer details stand-in no longer matches production Known details");
function currentBrowserRecoveryScope() {return scope;}
function currentGenerator() { return {label: "Synthetic", intakeSubtitle: "Synthetic", analyzeLabel: "Start Analysis"}; }
function currentProfile() {return {label: "Synthetic Profile"};}
function selectedPreset() {return null;}
function generationProfileIdForPayload() {return "synthetic-profile";}
function quoteCommercialStateIsOwned() {return false;}
function quoteSessionHasFreshOutputExports() {return Boolean(state.downloadFile);}
function dashboardCommercialsFromState() {return {};}
function collectTaxDetails() {return {rate: 0};}
function selectedPricingReferenceTax() {return {rate: 0};}
function selectedPricingReferenceCurrency() {return "SGD";}
function setQuoteCurrencyControls() {}
function quoteCommercialFieldIsTouched() {return false;}
// Taking a changed reference's currency and tax is covered by the rendered customer summary test; here they never change.
function takePricingReferenceTax() {return false;}
function takePricingReferenceTaxToGoOn() {return false;}
function takePricingReferenceCurrency() {return false;}
function collectQuoteCurrency() {return "SGD";}
function collectQuoteExchangeRate() {return 1;}
function collectRichTextDetails() {return {};}
function normalizeAnalysisMode() {return "standard";}
function normalizeRestorableOverlay(value) {return value;}
function normalizeQuoteCommercialTouched(value) {return value;}
function quoteDetailsWithSessionLogoMetadata(value) {return value;}
function basisChatBrowserSnapshot() {return null;}
function activeJobBrowserSnapshot() {return null;}
function sessionImageMetadata(value) {return value;}
function quoteBasisPersistenceProjection() {return {quote_basis: state.quoteBasis, quote_basis_sections: state.quoteBasisSections};}
function outputRowsToLineItems(value) {return value;}
function sessionFileRecordsFromDraft() {return state.images;}
function currentGenerationContext() {return {session_id: state.quoteSessionId, run_id: ""};}
function transitionGenerationContext(id) {state.quoteSessionId = id;}
function ensureClientQuoteSessionId() {return state.quoteSessionId;}
function currentQuoteSessionIsRestoredFromDashboard() {return false;}
function mergeDashboardQuoteSession() {}
function saveSessionState() {}
function serverQuoteCommercialReviewFromResponse() {return null;}
function errorReferenceFrom() {return "";}
function newClientErrorReference() {return "ERR-12345678";}
function quoteSessionDraftSynchronizationFailureMessage() {return "Synthetic save failure";}
function logClientEvent() {}
const GENERIC_FAILURE_MESSAGE = "Synthetic referenced failure";
// Codes on messages have their own test (tests/test_error_codes.py); here a message is only its words.
function withErrorCode(text) {return text;}
function genericFailureMessage() {return "Synthetic failure. Reference: ERR-12345678.";}
async function waitForUiPaint() {}
function showExcelGeneratingModal() {
  elements.excelGeneratingModal.hidden = false;
  elements.excelGeneratingSpinner.hidden = false;
}
function hideExcelGeneratingModal() {elements.excelGeneratingModal.hidden = true;}
async function postJson(url, payload) {
  assert.strictEqual(url, "/api/quote-sessions", "Only synthetic checkpoint saves are permitted");
  postCount++;
  const mode = saveMode;
  if (mode === "deferred") await new Promise(resolve => {
    releaseSave = resolve;
    checkpointRequestArrived?.();
  });
  if (mode === "failure") return {ok: false, status: 500, data: {}};
  savedDraft = clone(payload.draft_state);
  return {ok: true, status: 200, data: {status: mode === "bad_status" ? "unknown" : "saved",
    quote_session: {session_id: mode === "wrong_session" ? "quote-other" : payload.session_id,
      draft_version: (postCount + 1).toString(16).padStart(64, "0"), pricing_ledger: {revision: 0, rows: {}}}}};
}
function hasReferenceFilesForNavigation() {return state.images.length > 0;}
function hasReferenceFilesForAnalysis() {return hasReferenceFilesForNavigation();}
function initializeFreshPricingReference() {}
function resetQuoteFlowScroll() {}
function renderPendingPricingReferenceBasis() {}
function renderClarificationQuestions() {}
function renderProfileOptions() {elements.profileSelect.value = `${state.pricingReferenceSource}::${state.pricingReferenceId}`;}
function persistLastPricingReferenceSelection() {}
function syncSelectedPricingReference() {}
function syncControlStates() {updateSidePanelNav();}
function setWorkflowStage(value) {state.workflowStage = value;}
function invalidateBasisChatAuthority() {}
function renderBasisEmptyState() {}
function clearAiFailureBanner() {}
function forgetQuoteErrors() {}
function renderMessages() {}
function renderMatchSummary() {}
function renderPricingMatches() {}
function clearPricingReviewMessages() {}
function setResultStatus() {}
function renderQuoteCommercialReviewState() {}
function updateDownloadButton() {}
function hasSubmittedQuoteBasis() {return state.lineItems.length > 0;}
function hasCompletedQuoteBasis() {return state.basisConfirmed;}
function basisConfirmBlockReason() {return "";}
function referenceFilesChangedSinceAnalysis() {return false;}
// Upload's Next asks to start the analysis; what the window then does is covered by the rendered tests.
let startsAsked = 0;
function requestStartAnalysis() {assert.ok(!appIsBusy(), "Upload is still saving"); startsAsked++; return true;}
function confirmBasis() {throw new Error("Basis confirmation not part of these controls");}
// No analysis failed or waits to be read here, and the reference's own tax never changes.
function analysisToRunAgain() {return "";}
function keptDraftJobForPage() {return null;}
function askToCheckTypedCommercials() {}
function uploadPricesDiffer() {return false;}
// Its words are covered by tests/test_fixable_failures.py.
function quoteCommercialReviewText() {return "Synthetic pricing review";}
const stepMessagePopup = {source: ""};
// Where a blocked step speaks is covered by the rendered step-messages test.
const blockedStepMessage = {say() {}, refresh() {}, forget() {}};
function showBlockedAction() {}
function showBlockedBasisAction() {}
// The rate and a custom currency are covered by tests/test_own_currency_rate.py.
function syncQuoteExchangeRateField() {}
const PICKED_REFERENCE_GONE_SOURCE = "picked_reference_gone";
function exchangeRatesByKey() {return {};}
function exchangeRateIsMissing() {return false;}
function unusedCurrencyReason() {return "";}
// The "Quote not saved" choices (#209) are covered by the rendered two-browser test; these controls keep the plain dialog.
const quoteSaveConflict = {held() {return false;}, report() {return false;}, offerChoices() {return false;}, noteSize() {}};
// A refused save (#209 row 30) is covered by the rendered saved-changes test.
const refusedQuoteSave = {hold() {}, refused() {}, clear() {}, noteFiles() {}, say() {}};
// Which saves are this page's own (#209) is covered by tests/test_quote_page_saves.py and tests/test_leaving_the_page_browser.py.
const ownQuoteSaves = { page: "page-1", send: () => ({ headers: {} }), answered() {}, accepted() {}, copyWritten() {}, restore() {}, coversRestoredCopy() {}, forget() {}, unanswered: () => null, changeIsUnheard: () => false };
let entryNotKept = null, filesNotCopied = null;
const halfTypedReMessage = { now: () => null, restore() {} };
// What a file card shows is covered by tests/test_upload_marks_browser.py.
const filesWaiting = { files: [], here: () => [], lostOf: () => [], restore() {}, drop() {}, takeId() {} }, uploadCards = { mark() {} };
// So is a message that waits for another box (#209 row 52).
function otherBoxIsOpen() {return false;}
// What the rate box holds for a pick is covered by tests/test_exchange_rate_browser.py.
function rateIsForThePick() {return false;}
// What a refused price says is covered by tests/test_refused_press_browser.py.
function sayOpenPriceBox() {}
function queueActionButtonFocus(button) {button?.focus?.();}
const quoteSavePace = new (eval("(" + source.match(/^class QuoteSavePace \{[^]*?^\}/m)[0] + ")"))();
const DesignMeasurements = eval("(" + source.match(/^class DesignMeasurements \{[^]*?^\}/m)[0] + ")");
function quoteBasisIsTooLong() {return false;}
const draftFileContents = {noteServerFiles() {}, noteUnsavedCopy() {}, holdsBackList() {return false;}, listIsOwed() {return false;}, listIsConfirmed() {return true;}, listToSend(files) {return files;}, copySourceFor() {return "";}};
const functions = ["uploadHasWorkToClear", "canonicalPricingAuthorityText", "withQuoteStepLoading", "stepNotSaved", "showQuoteNotSavedModal", "staffAreTyping",
  "safeQuoteSessionId", "isPlainObject", "revisionNumber", "splitLines",
  "normalizeTextNewlines", "normalizedContentFingerprint", "pendingPricingReference",
  "safeQuoteSessionErrorReference", "canStartAnalysis",
  "currentPricingReference", "pricingReferenceSelectionFromValue", "pricingReferenceFromSelectionValue",
  "pricingReferenceSelectValue", "pendingPricingReferenceSelection", "pendingPricingReferenceSelectionChanged",
  "pricingReferenceChoiceIsOwed", "pickedPricingReference", "shownPricingReferenceValue",
  "applyPendingPricingReferenceSelection", "resetPendingPricingReferenceSelection", "handleProfileSelectionChange",
  "quoteCommercialReviewRequired", "quoteCommercialSnapshotPricingBasis", "clearQuoteCommercialReview", "clearGeneratedQuoteState", "setDownloadFiles",
  "quoteDraftHasAiAnalysis", "quoteDraftHasOutputState", "quoteHasDerivedResults", "quoteDependencyChangesForNext",
  "quoteDependencyChangeCopy", "hideQuoteDependencyConfirmModal", "cancelQuoteDependencyChange", "requestQuoteDependencyChangeConfirmation",
  "confirmQuoteDependencyChange", "missingDetailsReason", "missingUploadFields", "missingCustomerFields",
  "pictureLogoDataUrl", "missingQuoteCompanyFields", "missingDetailFields", "startAnalysisBlockReason", "uploadBlockReason", "uploadNextName",
  "standardServiceDecisionsForSave", "currentStandardServiceDecisions", "normalizeStandardServiceDecisions", "currentReinclusionRows", "withoutReincludedSelection", "outputIsOlder", "outputRowsAreTheLines", "quoteLineItems", "quoteWorkflowStage", "buildSessionSnapshot", "currentAnalysisFindings", "pendingReinclusionTagged", "pendingReinclusionDraftBasis", "recordSavedExclusions", "currentQuoteSessionDraftState", "currentQuoteSessionPayload", "buildPayload",
  "quoteSessionDraftComparisonKey", "rememberConfirmedQuoteSessionDraft", "rememberSavedDraftAsAcknowledged", "recoveryAcknowledgement", "draftApartFromPricingReview", "onlyPricingReviewChangedDraft", "quoteSessionDraftIsConfirmed", "saveCurrentQuoteSession",
  "recoveryDraftFingerprint", "recoveryDraftValueFingerprint", "setRecoveryAcknowledgedDraft", "rememberRecoveryAcknowledgedDraft", "forgetRecoveryAcknowledgedDraft",
  "validQuoteDraftVersion", "validPricingLedgerReceipt", "unchangedDraftLedgerMatches", "requireQuoteDraftReopen",
  "quoteHasRows", "openBoxHoldsSave", "saveQuoteSessionDraftState", "quoteSessionDraftStateCanSave", "quoteSessionSaveFailureFrom",
  "markQuoteSessionDraftSaveStarted",
  "quoteCommercialStrictDataEqual", "customerStepCheckpointForCurrent", "customerStepCheckpointWithAddedFieldDefaults", "customerStepTextsAsSaved",
  "customerStepCheckpointIsCurrent", "sameCustomerStep",
  "saveUploadStep", "goOnFromUpload", "advanceUploadStep", "advanceCustomerStep", "quoteBasisStepHasContent", "stepUnfinishedReason", "sidePanelBlockReason", "setSidePanel",
  "activeSidePanelIndex", "nextStepBlockReason", "updateSidePanelNav", "appIsBusy", "appBusyTitle", "quoteOutputProgressForNavigation",
  "commitActiveOutputEditor", "readPricingReferencesBeforeChoice", "goToNextSidePanel", "goToPreviousSidePanel", "quoteBasisWaitsForConfirm", "firstUnfinishedStep", "openingQuoteSidePanel", "lastOpenStepUpTo", "undecidedLines", "restoredQuoteSessionSidePanel"];
const WAITING_STAGES = ["analyzing", "generating"];
// No quote here holds a line; the rule for undecided lines runs in quote_truth_harness.cjs (opens).
const normalizeQuoteBasisSections = () => [];
let recoveryAcknowledgedDraft = {sessionId: "", version: "", fingerprint: ""};
eval(functions.map(extract).join("\n"));
function fresh() {
  state = {quoteSessionId: "quote-synthetic-checkpoint", pricingDraftVersion: "a".repeat(64), activeSidePanel: "customer",
    quoteSessionDraftSaveStarted: true, customerStepCheckpoint: null, customerStepCheckpointSaveBusy: false,
    pricingReferenceId: "reference-a", pricingReferenceSource: "company", quoteCommercialLifecycle: "NEW_UNINITIALISED",
    pricingReferenceSelectionIntent: null, quoteCommercialSnapshot: null, quoteCommercialReview: null,
    pricingReferences: ["a", "b"].map(id => ({id: `reference-${id}`, source: "company", digest_sha256: `sha256:${id.repeat(64)}`})),
    images: [{name: "synthetic.png", type: "image/png", size: 1, content_fingerprint: `sha256:${"c".repeat(64)}`}],
    quoteBasis: {}, quoteBasisSections: [], lineItems: [], outputRows: [], originalOutputRows: [],
    analysisFindings: [], blockingClarificationQuestions: [], pendingQuoteDependencyChanges: [],
    basisConfirmed: true, outputRevision: 0, downloadFile: null, pdfFile: null, boothDimensions: {},
    activeAppView: "quote", workflowStage: "basis_review", isRecoveryScopeTransitioning: false};
  scope = "synthetic-scope"; saveMode = "success"; savedDraft = null;
  activeOutputEditor = null; blockedEditorCommits = 0;
  quoteSessionInitialSavePromise = null; quoteSessionDraftSavePromise = null;
  quoteSessionDraftSaveTimer = null;
  quoteSessionConfirmedDraftSessionId = ""; quoteSessionConfirmedDraftKey = "";
  elements.profileSelect.value = "company::reference-a";
  elements.quoteDate.value = "2026-10-13";
  elements.quoteDependencyConfirmModal.hidden = true;
  elements.clientName.value = "Synthetic Customer";
  elements.knownDetails.value = "";
  state.headerLogo = {data_url: "data:image/png;base64,iVBORw0KGgo="};
  updateSidePanelNav();
}
// A quote still on Upload, before its analysis: the pricing reference is picked there.
function freshOnUpload() {fresh(); Object.assign(state, {activeSidePanel: "images", basisConfirmed: false, workflowStage: "details_review"}); startsAsked = 0; updateSidePanelNav();}
const railStep = (panel) => rail.find(n => n.dataset.sidePanel === panel);
function selectB() {elements.profileSelect.value = "company::reference-b"; handleProfileSelectionChange();}
function committedCheckpoint() {return clone(state.customerStepCheckpoint);}
function control(name, action) {action(); controls.push(name);}
(async () => {
  fresh();
  const noEditorPosts = postCount;
  await goToNextSidePanel();
  control("no Output editor permits acknowledged Customer Next", () => {
    assert.strictEqual(state.activeSidePanel, "quote_company");
    assert.strictEqual(postCount, noEditorPosts + 1);
    assert.strictEqual(customerStepCheckpointIsCurrent(), true);
  });
  freshOnUpload(); selectB();
  activeOutputEditor = {editor: {value: "1.005"}};
  const blockedState = clone(state), blockedPosts = postCount;
  await goToNextSidePanel();
  goToPreviousSidePanel();
  control("blocked Output editor prevents forward/backward navigation and save", () => {
    assert.strictEqual(blockedEditorCommits, 2);
    assert.deepStrictEqual(state, blockedState);
    assert.strictEqual(postCount, blockedPosts);
    assert.strictEqual(savedDraft, null);
    assert.strictEqual(activeOutputEditor.editor.value, "1.005");
  });
  for (const [name, digest] of [
    ["bare hex", "a".repeat(64)],
    ["malformed", "sha256:invalid"],
    ["truncated", `sha256:${"a".repeat(63)}`],
  ]) {
    fresh(); state.pricingReferences[0].digest_sha256 = digest;
    await goToNextSidePanel();
    control(`${name} pricing digest cannot save or unlock Customer`, () => {
      assert.strictEqual(customerStepCheckpointForCurrent(), null);
      assert.strictEqual(state.customerStepCheckpoint, null);
      assert.strictEqual(savedDraft, null);
      assert.strictEqual(state.activeSidePanel, "customer");
      assert.strictEqual(setSidePanel("quote_company"), false);
    });
  }
  freshOnUpload(); state.pricingReferences = [];
  control("missing pricing reference keeps Next off, and a press can still say why", () => {
    updateSidePanelNav();
    assert.strictEqual(elements.sideNextButton.getAttribute("aria-disabled"), "true");
    assert.strictEqual(elements.sideNextButton.disabled, false);
  });
  freshOnUpload(); selectB();
  control("fresh rail locked and selection remains pending", () => {
    for (const panel of SIDE_PANEL_SEQUENCE.slice(1)) assert.ok(railStep(panel).disabled, panel);
    assert.strictEqual(elements.sideNextButton.disabled, false);
    assert.strictEqual(setSidePanel("basis", {notify: true}), false);
    assert.strictEqual(state.pricingReferenceId, "reference-a");
    assert.strictEqual(state.pricingReferenceSelectionIntent.id, "reference-b");
  });
  await goToNextSidePanel();
  control("Upload's Next saves the picked reference, then asks to start the analysis", () => {
    assert.strictEqual(state.activeSidePanel, "images");
    assert.strictEqual(startsAsked, 1);
    assert.strictEqual(savedDraft.pricingReferenceId, "reference-b");
    assert.strictEqual(savedDraft.customerStepCheckpoint, null);
    assert.strictEqual(state.pricingReferenceSelectionIntent, null);
    assert.ok(railStep("basis").disabled && railStep("customer").disabled);
  });
  // The lines came back and were confirmed: Customer opens, and its own Next saves the checkpoint.
  Object.assign(state, {lineItems: [{description: "Synthetic basis"}], workflowStage: "basis_review", basisConfirmed: false});
  control("Customer stays locked until the lines are confirmed", () => {
    assert.strictEqual(setSidePanel("customer"), false);
    assert.strictEqual(setSidePanel("basis"), true);
    assert.ok(railStep("customer").disabled);
    state.basisConfirmed = true;
    assert.strictEqual(setSidePanel("customer"), true);
    assert.ok(railStep("quote_company").disabled);
  });
  await goToNextSidePanel();
  control("Next acknowledged before rail unlock and payload identity", () => {
    assert.strictEqual(state.activeSidePanel, "quote_company");
    assert.strictEqual(railStep("quote_company").disabled, false);
    assert.strictEqual(savedDraft.customerStepCheckpoint.pricingReferenceId, "reference-b");
    assert.strictEqual(savedDraft.customerStepCheckpoint.pricingReferenceDigest, `sha256:${"b".repeat(64)}`);
    // Quote Company is filled in here, so a quote opened again from this save goes on at Output.
    assert.strictEqual(savedDraft.firstUnfinishedStep, "output");
    assert.strictEqual(buildPayload().pricing_reference_id, "reference-b");
    assert.strictEqual(buildPayload().pricing_reference_source, "company");
    assert.strictEqual(buildPayload().pricing_reference.digest_sha256, `sha256:${"b".repeat(64)}`);
    assert.strictEqual(buildPayload().quote_session.draft_state.customerStepCheckpoint.pricingReferenceDigest, `sha256:${"b".repeat(64)}`);
    assert.deepStrictEqual(buildSessionSnapshot().customerStepCheckpoint, committedCheckpoint());
    assert.deepStrictEqual(currentQuoteSessionDraftState().customerStepCheckpoint, committedCheckpoint());
    assert.strictEqual(buildPayload().client.name, "Synthetic Customer");
  });
  const checkpoint = committedCheckpoint();
  control("valid refresh and Modify checkpoint", () => {
    assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "quote_company"}), "quote_company");
    assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "customer", outputRows: [{}]}, {restoreFurthestPanel: true}), "output");
    state.customerStepCheckpoint = Object.fromEntries(Object.entries(checkpoint).reverse());
    assert.strictEqual(customerStepCheckpointIsCurrent(), true, "JSON key order is not authority");
  });
  for (const [name, change, opens = "customer"] of [
    ["missing", () => {state.customerStepCheckpoint = null;}],
    ["malformed", () => {state.customerStepCheckpoint = {version: 1};}],
    ["wrong session", () => {state.quoteSessionId = "quote-replacement";}],
    ["wrong recovery scope", () => {scope = "other-scope";}],
    ["changed Customer", () => {elements.clientName.value = "Changed Synthetic Customer";}],
    // The pricing reference is chosen on Upload, so its review opens there.
    ["commercial review", () => {state.quoteCommercialReview = {status: QUOTE_COMMERCIAL_REVIEW_STATUS};}, "images"],
  ]) {
    fresh(); state.pricingReferenceId = "reference-b"; state.customerStepCheckpoint = clone(checkpoint); change();
    control(`${name} checkpoint cannot restore or rail-forward`, () => {
      state.outputRows = [{}];
      assert.strictEqual(setSidePanel("quote_company"), false);
      assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "output"}), opens);
    });
  }
  // The pricing reference and the Known details are chosen on Upload, which has its own checks: Customer stays saved.
  for (const [name, change] of [
    ["changed reference", () => {state.pricingReferences[1].digest_sha256 = `sha256:${"d".repeat(64)}`;}],
    ["another reference", () => {state.pricingReferenceId = "reference-a";}],
    ["Known details typed since", () => {elements.knownDetails.value = "Booth is 93 sqm";}],
  ]) {
    fresh(); state.pricingReferenceId = "reference-b"; state.customerStepCheckpoint = clone(checkpoint); change();
    control(`${name}: Customer needs no second save`, () => {
      state.outputRows = [{}];
      assert.strictEqual(customerStepCheckpointIsCurrent(), true);
      assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "output"}), "output");
    });
  }
  // Picked on Upload and not used yet: the later steps wait for it on the page, but the quote opens again without the pick.
  fresh(); state.pricingReferenceId = "reference-b"; state.customerStepCheckpoint = clone(checkpoint); state.outputRows = [{}];
  elements.profileSelect.value = "company::reference-a"; handleProfileSelectionChange();
  control("a pick that is not used yet is not saved as the step the quote is at", () => {
    assert.strictEqual(firstUnfinishedStep(), "images");
    assert.strictEqual(currentQuoteSessionDraftState().firstUnfinishedStep, "output");
    state.images = [];
    assert.strictEqual(currentQuoteSessionDraftState().firstUnfinishedStep, "images", "a quote without files is at Upload");
  });
  // #385: quotes saved before the Known details box have no known_details in their checkpoint.
  assert.strictEqual(checkpoint.customer.project.known_details, "", "the saved checkpoint carries the empty Known details box");
  const olderCheckpoint = clone(checkpoint);
  delete olderCheckpoint.customer.project.known_details;
  fresh(); state.pricingReferenceId = "reference-b"; state.customerStepCheckpoint = clone(olderCheckpoint);
  control("older checkpoint without Known details restores and rail-forwards", () => {
    state.outputRows = [{}];
    assert.strictEqual(customerStepCheckpointIsCurrent(), true);
    assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "output"}), "output");
    assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "customer", outputRows: [{}]}, {restoreFurthestPanel: true}), "output");
    assert.strictEqual(setSidePanel("quote_company"), true);
    assert.deepStrictEqual(state.customerStepCheckpoint, olderCheckpoint, "the saved record is read, never rewritten");
  });
  for (const [name, saved, change] of [
    ["older checkpoint, changed Customer", olderCheckpoint, () => {elements.clientName.value = "Changed Synthetic Customer";}],
    ["older checkpoint, changed show name", olderCheckpoint, () => {elements.showName.value = "Changed Synthetic Show";}],
    ["older checkpoint without project", {...checkpoint, customer: {...checkpoint.customer, project: undefined}}, () => {}],
  ]) {
    fresh(); state.pricingReferenceId = "reference-b"; state.customerStepCheckpoint = clone(saved); change();
    control(`${name} reopens at Customer`, () => {
      state.outputRows = [{}];
      assert.strictEqual(customerStepCheckpointIsCurrent(), false);
      assert.strictEqual(setSidePanel("quote_company"), false);
      assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "output"}), "customer");
    });
  }
  // #445: the server keeps each white space of a saved text as one space (quote_session_draft_state_value), while the boxes
  // show a name or title typed on two lines as it was typed. These are the texts tests/test_customer_checkpoint.py sent
  // through the server's own saving. A page left open over the update still holds the text as it was typed. Show name is a plain
  // box that shows the server's text when reopened, so it never had the fault.
  const typed = JSON.parse(process.env.SQAG_CHECKPOINT_TEXTS || "null");
  if (typed) {
    const boxes = {clientName: ["client", "name"], clientAttention: ["client", "attention"], clientTitle: ["client", "title"], clientAddress: ["client", "address"],
      projectTitle: ["project", "title"], showName: ["project", "show_name"], projectNumber: ["project_number"]};
    for (const [box, path] of Object.entries(boxes)) for (const [name, {text, saved}] of Object.entries(typed)) for (const [holder, kept] of [["server", saved], ["open page", text]]) {
      fresh(); elements[box].value = text; state.customerStepCheckpoint = clone(customerStepCheckpointForCurrent());
      const owner = path.slice(0, -1).reduce((at, key) => at[key], state.customerStepCheckpoint.customer);
      owner[path.at(-1)] = kept;
      control(`${box} typed ${name} is still the same one, held by the ${holder}`, () => {
        state.outputRows = [{}];
        assert.strictEqual(customerStepCheckpointIsCurrent(), true);
        assert.strictEqual(restoredQuoteSessionSidePanel({activeSidePanel: "output"}), "output");
        elements[box].value = `${text} changed`;
        assert.strictEqual(customerStepCheckpointIsCurrent(), false, "another text is a change");
      });
      elements[box].value = "Synthetic";
    }
  }
  for (const mode of ["failure", "wrong_session", "bad_status"]) {
    fresh(); saveMode = mode; await goToNextSidePanel();
    control(`${mode} acknowledgement keeps Customer locked`, () => {
      assert.strictEqual(state.activeSidePanel, "customer");
      assert.strictEqual(customerStepCheckpointIsCurrent(), false);
      assert.strictEqual(state.customerStepCheckpoint, null);
      assert.strictEqual(elements.clientName.value, "Synthetic Customer");
    });
  }
  fresh(); saveMode = "deferred";
  const requestArrived = new Promise(resolve => {checkpointRequestArrived = resolve;});
  const advancing = goToNextSidePanel();
  let arrivalTimeout;
  try {
    await Promise.race([requestArrived, new Promise((_, reject) => {
      arrivalTimeout = setTimeout(() => reject(new Error("Synthetic checkpoint request did not arrive")), 5000);
    })]);
  } finally {clearTimeout(arrivalTimeout); checkpointRequestArrived = null;}
  assert.ok(releaseSave);
  control("pending acknowledgement does not unlock", () => {
    assert.strictEqual(state.activeSidePanel, "customer");
    assert.strictEqual(setSidePanel("quote_company"), false);
  });
  elements.clientName.value = "New Synthetic Input"; releaseSave(); await advancing;
  control("stale acknowledgement cannot unlock replacement inputs", () => {
    assert.strictEqual(state.activeSidePanel, "customer");
    assert.strictEqual(state.customerStepCheckpoint, null);
  });
  fresh(); await goToNextSidePanel(); setSidePanel("images");
  const previous = committedCheckpoint();
  state.lineItems = [{description: "Synthetic existing basis"}]; state.outputRows = [{description: "Synthetic row"}];
  state.downloadFile = {url: "/synthetic.xlsx"}; selectB(); await goToNextSidePanel();
  control("existing results require confirmation", () => {
    assert.strictEqual(state.activeSidePanel, "images");
    assert.deepStrictEqual(state.pendingQuoteDependencyChanges, ["pricing_reference"]);
    assert.strictEqual(state.pricingReferenceId, "reference-a"); assert.strictEqual(state.outputRows.length, 1);
  });
  cancelQuoteDependencyChange();
  control("cancel puts the saved reference back and keeps results", () => {
    assert.deepStrictEqual(state.customerStepCheckpoint, previous);
    assert.strictEqual(state.pricingReferenceId, "reference-a"); assert.strictEqual(state.outputRows.length, 1);
    assert.strictEqual(elements.quoteDependencyConfirmModal.hidden, true);
    assert.strictEqual(state.pricingReferenceSelectionIntent, null);
    assert.strictEqual(elements.profileSelect.value, "company::reference-a");
  });
  await goToNextSidePanel();
  control("next after cancel does not ask again", () => {
    assert.deepStrictEqual(state.pendingQuoteDependencyChanges, []);
    assert.strictEqual(elements.quoteDependencyConfirmModal.hidden, true);
    assert.strictEqual(state.activeSidePanel, "basis");
    assert.strictEqual(state.pricingReferenceId, "reference-a"); assert.strictEqual(state.outputRows.length, 1);
  });
  setSidePanel("images"); selectB();
  control("a pick not taken yet keeps the later steps closed", () => {
    for (const panel of SIDE_PANEL_SEQUENCE.slice(1)) assert.strictEqual(setSidePanel(panel), false, panel);
    assert.strictEqual(state.pricingReferenceSelectionIntent?.id, "reference-b");
    assert.strictEqual(shownPricingReferenceValue(), "company::reference-b");
    assert.strictEqual(state.pricingReferenceId, "reference-a");
    assert.deepStrictEqual(state.customerStepCheckpoint, previous); assert.strictEqual(state.outputRows.length, 1);
  });
  startsAsked = 0;
  await goToNextSidePanel(); await confirmQuoteDependencyChange();
  control("accept commits, saves and drops the old results, then asks to start the analysis", () => {
    assert.strictEqual(state.activeSidePanel, "images"); assert.strictEqual(state.pricingReferenceId, "reference-b");
    assert.strictEqual(state.lineItems.length, 0); assert.strictEqual(state.outputRows.length, 0);
    assert.strictEqual(state.downloadFile, null); assert.strictEqual(state.basisConfirmed, false);
    assert.strictEqual(savedDraft.pricingReferenceId, "reference-b"); assert.strictEqual(startsAsked, 1);
    assert.strictEqual(customerStepCheckpointIsCurrent(), true, "what staff typed on Customer stays saved");
    assert.strictEqual(setSidePanel("customer"), false);
  });
  elements.profileSelect.value = "company::reference-b"; handleProfileSelectionChange();
  const before = postCount; await goToNextSidePanel();
  control("unchanged reference no dependency confirmation", () => {
    assert.strictEqual(elements.quoteDependencyConfirmModal.hidden, true);
    assert.strictEqual(postCount, before, "Next on an unchanged, saved Upload step saves nothing");
    assert.strictEqual(startsAsked, 2);
  });
  selectB(); elements.profileSelect.value = "company::reference-a"; handleProfileSelectionChange();
  control("same panel preserves selection intent", () => {
    const intent = clone(state.pricingReferenceSelectionIntent); setSidePanel("images");
    assert.deepStrictEqual(state.pricingReferenceSelectionIntent, intent);
  });
  console.log(JSON.stringify({controls, synthetic_session_save_requests: postCount, ai: "switched off"}));
})().catch(error => {console.error(error); process.exitCode = 1;});
