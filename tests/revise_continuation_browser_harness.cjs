// #430 R3: the browser sends a Re reply with the AI's open question only while that question is the latest
// result on the same basis. Real app.js Re functions; the server, timers and DOM are synthetic stand-ins.
const fs = require("fs");
const assert = require("assert");
const source = fs.readFileSync("webapp/static/app.js", "utf8");

// Names this slice adds may be missing on an older app.js; the scenarios then fail on behaviour, not on a name.
const ADDED = new Set(["canonicalBasisChatContinuation", "currentBasisChatContinuation", "BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE",
  "freezeBasisChatRecord", "BASIS_CHAT_FROZEN_RECORDS", "BASIS_CHAT_ORIGINS"]);
// The app.js before #445 has these two instead, so that its long quotes also fail on what it does.
const EARLIER = new Set(["basisChatTooLongMessage", "BASIS_CHAT_QUOTE_TOO_LONG_MESSAGE"]);
function extract(name) {
  let start = source.indexOf(`function ${name}(`);
  if (start < 0 && (ADDED.has(name) || EARLIER.has(name))) return "";
  assert.ok(start >= 0, `Missing function ${name}`);
  if (source.slice(start - 6, start) === "async ") start -= 6;
  const body = source.indexOf(") {", start) + 2;
  let depth = 0;
  for (let index = body; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    if (source[index] === "}" && --depth === 0) return source.slice(start, index + 1);
  }
  throw new Error(`Unclosed function ${name}`);
}
function extractConst(name) {
  const start = source.indexOf(`const ${name} =`);
  if (start < 0 && (EARLIER.has(name) || (ADDED.has(name) && !name.endsWith("_MESSAGE")))) return "";
  if (start < 0 && ADDED.has(name)) return `const ${name} = "I could not use that question any more. Please send the full change in one message.";`;
  assert.ok(start >= 0, `Missing const ${name}`);
  return source.slice(start, source.indexOf(";\n", start) + 1);
}

let basisChatRuntimeAuthority = null;
const state = {
  browserRecoveryScope: "scope-r3",
  quoteSessionId: "quote-r3-synthetic",
  outputRevision: 2,
  images: [{ name: "booth.png", type: "image/png" }],
  quoteBasisSections: [{
    id: "walls", title: "Walls",
    lines: [
      { id: "wall", tag: "Confirm", text: "Feature wall 4m W x 3m H with laminate finish", quantity: 12, unit: "sqm" },
      { id: "door", tag: "Include", text: "White hinged door", quantity: 1, unit: "nos" },
    ],
  }],
  quoteBasis: {},
  basisChat: {
    scope: "line", field: "walls", sectionId: "walls", lineIndex: 0,
    line: "Confirm: Feature wall 4m W x 3m H with laminate finish", quantity: 12, unit: "sqm", quantityLabel: "12 sqm",
    proposal: null, authorityOwner: null, busyOwnerId: null, completionNotice: null,
  },
  activeJob: null,
  isAnalysisRunning: false,
};
const elements = {
  basisChatOverlay: { hidden: true },
  basisChatPrompt: { value: "", disabled: false },
  basisChatSendButton: { disabled: false },
  basisChatApplyButton: { disabled: false },
  basisChatKeepButton: { disabled: false },
  basisChatMessages: null,
};
function quoteBasisFromSections(sections) {
  const result = {};
  for (const section of sections) result[section.id] = section.lines.map((line) => `${line.tag}: ${line.text}`).join("\n");
  return result;
}
state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
function selectedBasisLine() { return state.quoteBasisSections[0].lines[state.basisChat.lineIndex]; }
function currentBrowserRecoveryScope() { return state.browserRecoveryScope; }
function activeJobMaxAgeMs() { return 600000; }
// What a quote can hold is checked elsewhere (tests/test_long_quotes.py); here a quote is too long over this many lines.
let mostLines = Infinity;
function quoteBasisIsTooLong(sections) { return sections.flatMap((section) => section.lines).length > mostLines; }
function syncControlStates() {}
function renderMessages() {}
function saveSessionState() {}
const shown = [];
function appendBasisChatMessage(_role, text) { shown.push(text); }
function appendBasisChatTyping() { return null; }
function startElapsedTimer() {}
function stopElapsedTimer() {}
function removeBasisChatTyping() {}
function resetBasisChatProposal() { state.basisChat.proposal = null; }
const basisAnswerJump = { go() {} };
function canStartAnalysis() { return true; }
function buildPayload() { return { quote_session: { session_id: state.quoteSessionId } }; }
async function delay() {}
let counter = 0;
function token() { counter += 1; return `r3proof${String(counter).padStart(4, "0")}`; }
function newClientJobId() { return `job-${token()}`; }
function newClientOperationId() { return `operation-${token()}`; }
function newClientErrorReference() { return "ERR-0A1B2C3D"; }
function logClientEvent() {}
function authenticationRecoveryNavigating() { return false; }
function newBasisChatLineageId() { return `lineage-${token()}`; }

// The synthetic server: every request is recorded; each reply is the next queued outcome.
const sent = [];
const outcomes = [];
async function startJob(type, payload, options) {
  sent.push(JSON.parse(JSON.stringify(payload.basis_chat)));
  const outcome = outcomes.shift();
  if (outcome.blocked) return { ok: false, data: { status: "blocked", errors: [outcome.blocked] } };
  outcome.jobId = options.jobId;
  pending.set(options.jobId, outcome);
  return { ok: true, data: { job_id: options.jobId, type, status: "queued", created_at: new Date().toISOString() } };
}
const pending = new Map();
async function getJson(url) {
  const jobId = decodeURIComponent(url.split("/").pop());
  const outcome = pending.get(jobId);
  return { ok: true, data: { job_id: jobId, type: "basis_chat", status: outcome.status || "completed",
    created_at: new Date().toISOString(), result: outcome.result } };
}

eval([
  "MAX_REFERENCE_IMAGES", "ACTIVE_JOB_CLOCK_SKEW_MS", "BASIS_CHAT_PROPOSAL_ORIGIN_VERSION", "BASIS_CHAT_LINEAGE_VERSION", "BASIS_CHAT_OPERATION_VERSION",
  "BASIS_CHAT_AUTHORITY_MAX_DEPTH", "BASIS_CHAT_AUTHORITY_MAX_NODES", "BASIS_CHAT_FROZEN_RECORDS", "BASIS_CHAT_ORIGINS", "FINAL_JOB_STATUSES", "GENERIC_FAILURE_MESSAGE", "FAILURE_REASON_MESSAGES", "FAILURE_CODE_MESSAGES", "JOB_GONE_MESSAGE", "ERROR_CODES",
  "BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE", "QUOTE_TOO_LONG_MESSAGE", "BASIS_CHAT_QUOTE_TOO_LONG_MESSAGE",
].map(extractConst).join("\n").replace(/^const /gm, "var "));
var QuoteBasisTooLarge = eval("(" + /\nclass (QuoteBasisTooLarge [^\n]+)/.exec(source)[1].replace(/^/, "class ") + ")");
eval(source.slice(source.indexOf("const BASIS_CHAT_ADMISSION_MESSAGES"), source.indexOf("]);", source.indexOf("const BASIS_CHAT_ADMISSION_MESSAGES")) + 3).replace(/^const /, "var "));
eval([
  "basisChatRuntimeToken", "basisChatRuntimeTokenIsCurrent", "basisChatRuntimeAuthorityMatches",
  "mintBasisChatRuntimeAuthority", "basisChatRuntimeOperationIsOwned", "bindBasisChatRuntimeOperation",
  "revokeBasisChatRuntimeAuthority", "renderBasisChatBusyControls",
  "basisChatAuthorityRecordKeys", "detachedBasisChatAuthorityValue", "recursivelyFreezeBasisChatAuthority", "freezeBasisChatRecord", "basisChatTooLongMessage",
  "basisChatAuthorityStrictEqual", "basisChatRequireExactKeys", "admittedBasisChatSections",
  "admittedBasisChatMap", "canonicalBasisChatSelector", "rawBasisChatTarget",
  "canonicalBasisChatProposalOrigin", "currentBasisChatAuthority", "basisChatProposalOrigin",
  "basisChatOriginIsCurrent", "canonicalBasisChatLineage", "newBasisChatLineage", "basisChatLineageIsCurrent",
  "canonicalBasisChatAuthorityOwner", "basisChatIsoTimestamp", "canonicalBasisChatOperation",
  "basisChatOperationIsCurrent", "canonicalBasisChatJobResponse", "bindBasisChatServerOperation",
  "basisChatIsKept", "invalidateBasisChatAuthority", "installBasisChatOwner", "completeBasisChatOwner", "finishBasisChatNotice",
  "basisChatProposalAlias", "setBasisChatBusy", "canonicalTargetOnlyBasisChatProposal", "setBasisChatProposal",
  "normalizeServerBasisChatProposal", "pollBasisChatOperation", "buildAiBasisChatResponse", "handleBasisChatSubmit",
  "referenceFileType", "basisChatPayload", "basisChatFriendlyError", "genericFailureMessage", "errorReferenceFrom", "errorCodeFrom", "withErrorCode", "failureMessage",
  "genericFailureMessages", "isPlainObject", "ownAnswer", "jobAnswerIsComplete", "readJob", "isInterruptedJobPoll", "startJobOnce",
  "canonicalBasisChatContinuation", "canonicalBasisChatCompletionNotice", "currentBasisChatContinuation",
  "basisChatBrowserSnapshot", "restoreBasisChatTransientAuthority", "normalizeActiveJob", "activeJobBrowserSnapshot",
].map(extract).join("\n"));
if (typeof currentBasisChatContinuation !== "function") var currentBasisChatContinuation = () => null;

const QUESTION = { status: "answered", type: "clarification", source: "synthetic", question: "What size should the wall be?" };
const ANSWER = { status: "answered", type: "answer", source: "synthetic", answer: "4m x 3m is 12 sqm." };
// What finish_basis_chat_job stores when the AI gave no answer, and when it gave one that Re refuses.
const FAILED = { status: "failed", error_reference: "ERR-0A1B2C3D", error_code: "ANALYSIS_FAILED",
  errors: ["Failed. Please try again. Contact support if this keeps happening. Reference: ERR-0A1B2C3D."] };
const REFUSAL = { status: "answered", type: "clarification", source: "openrouter", ai_used: true, error_reference: "ERR-0A1B2C3D",
  failure_code: "basis_chat_reply_unusable",
  question: 'Sorry, I did not understand that. Could you please explain what you meant by "do 12 by 5 Jan"? If you want a new quantity, just tell me like this: "make it 12". Reference: ERR-0A1B2C3D.' };

async function send(text, outcome) {
  outcomes.push(outcome);
  elements.basisChatPrompt.value = text;
  await handleBasisChatSubmit({ preventDefault() {} });
  assert.strictEqual(outcomes.length, 0, "every queued reply was used");
  return sent[sent.length - 1];
}
function lastJobId() { return [...pending.values()].pop().jobId; }
// A reload while a Re message runs (PR 529 G2 L1): the page saves its browser copy as the real save does, unloads
// before the POST answered ("starting") or while the job is polled ("running"), then a fresh runtime restores
// that copy and resumes. `read` answers the resumed page's first job read instead of the server; `edit` changes
// the saved operation first. Returns the saved copy.
async function sendThenReload(text, phase, outcome, { read = null, edit = null } = {}) {
  let saved = null;
  const save = () => {
    saved = { chat: JSON.parse(JSON.stringify(basisChatBrowserSnapshot())), job: JSON.parse(JSON.stringify(activeJobBrowserSnapshot())) };
  };
  const realStartJob = startJob;
  const realGetJson = getJson;
  outcomes.push(outcome);
  if (phase === "starting") {
    startJob = async (type, payload, options) => {
      save();
      await realStartJob(type, payload, options);
      return { ok: false, data: { page_unloading: true } };
    };
  } else {
    getJson = async () => { save(); return { ok: false, data: { page_unloading: true } }; };
  }
  elements.basisChatPrompt.value = text;
  try {
    await handleBasisChatSubmit({ preventDefault() {} });
  } finally {
    startJob = realStartJob;
    getJson = realGetJson;
  }
  assert.strictEqual(outcomes.length, 0, "every queued reply was used");
  assert.ok(saved && saved.job && saved.job.phase === phase, `the page unloaded with a ${phase} Re operation`);
  if (edit) edit(saved.job);
  revokeBasisChatRuntimeAuthority();
  state.activeJob = null;
  const active = restoreBasisChatTransientAuthority(saved.chat, saved.job);
  if (read) getJson = async () => { getJson = realGetJson; return read; };
  try {
    await buildAiBasisChatResponse(active.text, { resume: true, operation: active, token: basisChatRuntimeToken() });
  } finally {
    getJson = realGetJson;
  }
  return saved;
}
function resetBasis() {
  state.quoteBasisSections[0].lines[1].text = "White hinged door";
  state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
  state.quoteSessionId = "quote-r3-synthetic";
  invalidateBasisChatAuthority();
}

// A quote of this many catalogue-priced lines, each with a row, or of lines with this many possible matches each.
function useLongQuote(count, choices = 0) {
  const possible = Array.from({ length: choices }, (_, index) => ({
    pricing_keyword: `synthetic-stool-${index}`, description: `nos. stool ${index + 1}`, section: "Synthetic Walls",
    unit: "nos", score: 56, reference_section: "Synthetic Walls",
  }));
  const price = { pricing_keyword: "synthetic-panel", catalog_unit_price: 14.4, catalog_description: "sqm synthetic panel",
    pricing_reference_description: "sqm synthetic panel" };
  const numbers = Array.from({ length: count }, (_, index) => index);
  state.quoteBasisSections = [{ id: "walls", title: "Walls", lines: numbers.map((index) => ({
    id: `long-${index}`, source_line_item_id: `long-${index}`, text: `Synthetic panel ${index}`, quantity: index + 1, unit: "sqm", confidence: 95,
    ...(choices ? { tag: "Custom", custom_pricing: true, possible_pricing_matches: structuredClone(possible) } : { tag: "Include", ...price }),
  })) }];
  state.lineItems = numbers.map((index) => ({
    source_basis_line_id: `long-${index}`, section: "Walls", description: `Synthetic panel ${index}`, quantity: index + 1, unit: "sqm",
    price_mode: "Priced", status: "priced", display_price: "", unit_price_override: "", ...price,
    pricing_authority: { version: 1, variant: "catalog", pricing_reference_id: "synthetic", pricing_reference_revision: "one",
      catalog_item_id: "synthetic-panel", unit: "sqm", currency: "SGD", price: 14.4 },
  }));
  state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
  invalidateBasisChatAuthority();
  const [line] = state.quoteBasisSections[0].lines;
  Object.assign(state.basisChat, { line: `${line.tag}: ${line.text}`, quantity: 1, unit: "sqm", quantityLabel: "1 sqm" });
}

// #445: Re holds the change of a line on a quote of any size that can be saved: one message to the AI, and its change is
// shown, kept in the browser copy and ready for Apply.
async function longQuotes() {
  const answers = [];
  for (const [count, choices] of [[1000, 0], [80, 40]]) {
    useLongQuote(count, choices);
    const changed = structuredClone(state.quoteBasisSections);
    changed[0].lines[0].text = "Synthetic panel in blue";
    const before = sent.length;
    await send("make it blue", { result: { status: "answered", type: "proposal", source: "synthetic", ai_used: true, proposal: {
      message: "Made it blue.", quote_basis: quoteBasisFromSections(changed), quote_basis_sections: changed } } });
    const copy = basisChatBrowserSnapshot();
    const proposal = state.basisChat.proposal && detachedBasisChatAuthorityValue(state.basisChat.proposal);
    answers.push({
      messages: sent.length - before, notice: state.basisChat.completionNotice,
      held: proposal?.quoteBasisSections?.[0].lines[0].text, kept: copy.proposal?.quoteBasisSections?.[0].lines[0].text,
      lines: proposal?.quoteBasisSections?.[0].lines.length,
      canApply: Boolean(proposal && canonicalTargetOnlyBasisChatProposal(proposal, proposal._origin, proposal._lineage, basisChatRuntimeToken())),
    });
  }
  // One line over what a quote can hold: refused before the AI is asked, so nothing is charged for a change that cannot be kept.
  useLongQuote(80);
  mostLines = 79;
  const before = sent.length;
  elements.basisChatPrompt.value = "make it blue";
  await handleBasisChatSubmit({ preventDefault() {} });
  answers.push({ messages: sent.length - before, said: shown.at(-1) });
  return answers;
}

(async () => {
  if (process.argv[2] === "long-quotes") {
    process.stdout.write(JSON.stringify(await longQuotes()));
    return;
  }
  // 1. A question back keeps its server job; the next message replies to it; an answer ends it.
  let request = await send("size not correct", { result: QUESTION });
  assert.ok(!("continues_job_id" in request));
  const asked = lastJobId();
  assert.strictEqual(state.basisChat.completionNotice.kind, "clarification");
  assert.strictEqual(state.basisChat.completionNotice.continuation.jobId, asked);
  request = await send("5 m wide", { result: ANSWER });
  assert.strictEqual(request.continues_job_id, asked);
  assert.strictEqual(state.basisChat.completionNotice.kind, "answer");
  assert.strictEqual(currentBasisChatContinuation(), null);
  request = await send("and the door?", { result: ANSWER });
  assert.ok(!("continues_job_id" in request), "an answer ends the conversation");

  // 2. A chain: a second question replaces the first, and the reply goes with the newest one.
  resetBasis();
  await send("size not correct", { result: QUESTION });
  const first = lastJobId();
  request = await send("bigger", { result: QUESTION });
  assert.strictEqual(request.continues_job_id, first);
  const second = lastJobId();
  request = await send("6 m wide", { result: ANSWER });
  assert.strictEqual(request.continues_job_id, second);

  // 3. Drop points: Discard, Keep, Apply, row switch and quote switch all clear the notice; a basis edit makes it stale.
  for (const [name, drop] of [
    ["clear (Discard, Keep, Apply, row or quote switch)", () => invalidateBasisChatAuthority()],
    ["other line edited", () => {
      state.quoteBasisSections[0].lines[1].text = "Black hinged door";
      state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
    }],
    ["other quote", () => { state.quoteSessionId = "quote-r3-another"; }],
    ["output rebuilt", () => { state.outputRevision += 1; }],
  ]) {
    resetBasis();
    await send("size not correct", { result: QUESTION });
    drop();
    request = await send("5 m wide", { result: ANSWER });
    assert.ok(!("continues_job_id" in request), `continuation must drop on: ${name}`);
  }

  // 4. A failed reply keeps the question open; the server's refusal text closes it.
  resetBasis();
  await send("size not correct", { result: QUESTION });
  const open = lastJobId();
  request = await send("5 m wide", { status: "failed", result: FAILED });
  assert.strictEqual(request.continues_job_id, open);
  assert.strictEqual(state.basisChat.completionNotice.kind, "error");
  request = await send("5 m wide please", { blocked: BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE });
  assert.strictEqual(request.continues_job_id, open);
  assert.strictEqual(state.basisChat.completionNotice.message, BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE + " Code: NEEDS_INPUT.");
  assert.strictEqual(state.basisChat.completionNotice.continuation, undefined);
  request = await send("Feature wall 5m W x 3m H", { result: ANSWER });
  assert.ok(!("continues_job_id" in request), "a refused question is not sent again");

  // An answer Re refuses is its reply in the chat, word for word, and the next message goes with that job, also when the
  // page was reloaded while the answer was on its way.
  for (const phase of ["", "running", "starting"]) {
    resetBasis();
    await send("size not correct", { result: QUESTION });
    const before = lastJobId();
    if (phase) await sendThenReload("please do 12 by 5 Jan", phase, { result: REFUSAL });
    else await send("please do 12 by 5 Jan", { result: REFUSAL });
    assert.strictEqual(sent[sent.length - 1].continues_job_id, before);
    const refused = lastJobId();
    assert.strictEqual(state.basisChat.completionNotice.kind, "clarification");
    assert.strictEqual(state.basisChat.completionNotice.message, REFUSAL.question);
    request = await send("make it 12", { result: ANSWER });
    assert.strictEqual(request.continues_job_id, refused, `the next message replies to Re (${phase || "no reload"})`);
  }

  // 5. Saved state: the new shape reloads and keeps the question; the old shape still loads with none.
  resetBasis();
  await send("size not correct", { result: QUESTION });
  const saved = JSON.parse(JSON.stringify(basisChatBrowserSnapshot()));
  const savedJob = lastJobId();
  invalidateBasisChatAuthority();
  assert.strictEqual(restoreBasisChatTransientAuthority(saved, null), null);
  assert.strictEqual(state.basisChat.completionNotice.kind, "clarification");
  request = await send("5 m wide", { result: ANSWER });
  assert.strictEqual(request.continues_job_id, savedJob, "a reload keeps the open question");
  const oldShape = { ...saved, completionNotice: { lineageId: saved.completionNotice.lineageId, kind: "answer", message: "What size?" } };
  restoreBasisChatTransientAuthority(oldShape, null);
  assert.strictEqual(state.basisChat.completionNotice.kind, "answer");
  request = await send("5 m wide", { result: ANSWER });
  assert.ok(!("continues_job_id" in request), "the old saved shape carries no question");
  // A reload after the basis changed keeps the bubble but sends no stale question.
  restoreBasisChatTransientAuthority(saved, null);
  state.quoteBasisSections[0].lines[1].text = "Black hinged door";
  state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
  request = await send("5 m wide", { result: ANSWER });
  assert.ok(!("continues_job_id" in request), "a reload on a changed basis drops the question");

  // 6. Invalid saved notices are refused, as every other invalid saved authority.
  const continuation = saved.completionNotice.continuation;
  for (const notice of [
    { lineageId: "lineage-r3proofbad1", kind: "clarification", message: "What size?" },
    { lineageId: "lineage-r3proofbad2", kind: "answer", message: "Fine.", continuation },
    { lineageId: "lineage-r3proofbad3", kind: "clarification", message: "What size?", continuation: { ...continuation, jobId: "../job" } },
    { lineageId: "lineage-r3proofbad4", kind: "clarification", message: "What size?", continuation: { ...continuation, extra: true } },
    { lineageId: "lineage-r3proofbad5", kind: "question", message: "What size?", continuation },
  ]) assert.throws(() => canonicalBasisChatCompletionNotice(notice), TypeError, JSON.stringify(notice.kind));

  // 7. While a Re message runs, there is no open question to reply to.
  resetBasis();
  await send("size not correct", { result: QUESTION });
  state.basisChat.busyOwnerId = "operation-r3proofbusy";
  assert.strictEqual(currentBasisChatContinuation(), null);
  state.basisChat.busyOwnerId = null;
  assert.ok(currentBasisChatContinuation());

  // 8. A reload while a reply to the question runs (PR 529 G2 L1). The saved Re operation keeps the question's
  // job, so a reply that then fails leaves the question open, as without a reload; an answer ends it. The reply is
  // sent once: resuming never sends it again. A job the server no longer has (a restart) answers 404.
  const NOT_FOUND = { ok: false, status: 404, data: { error: "Not found", error_code: "NOT_FOUND" } };
  for (const [phase, ending, outcome, read, keeps] of [
    ["running", "fails", { status: "failed", result: FAILED }, null, true],
    ["starting", "fails", { status: "failed", result: FAILED }, null, true],
    ["running", "is not found", { status: "failed", result: FAILED }, NOT_FOUND, true],
    ["starting", "is not found", { status: "failed", result: FAILED }, NOT_FOUND, true],
    // The server never sends these two; they guard the page: no words to show, and a change it cannot read.
    ["running", "is empty", { result: { ...ANSWER, answer: "" } }, null, true],
    ["running", "cannot be read", { result: { status: "answered", type: "proposal", source: "synthetic", proposal: {} } }, null, true],
    ["running", "is answered", { result: ANSWER }, null, false],
    ["starting", "is answered", { result: ANSWER }, null, false],
  ]) {
    const label = `reload while the reply is ${phase}, then it ${ending}`;
    resetBasis();
    await send("size not correct", { result: QUESTION });
    const asked = lastJobId();
    const sends = sent.length;
    const saved = await sendThenReload("5 m wide", phase, outcome, { read });
    assert.strictEqual(sent.length, sends + 1, `${label}: the reply was sent once`);
    assert.strictEqual(sent[sent.length - 1].continues_job_id, asked, `${label}: the reply went with the question`);
    const notice = state.basisChat.completionNotice;
    assert.ok(notice, `${label}: the resumed reply shows a result`);
    assert.strictEqual(notice.kind, outcome.result === ANSWER ? "answer" : "error", label);
    if (keeps) assert.strictEqual(notice.continuation && notice.continuation.jobId, asked, `${label}: the question stays open`);
    else assert.strictEqual(notice.continuation, undefined, `${label}: the question is closed`);
    const next = await send("5 m wide please", { result: ANSWER });
    if (keeps) assert.strictEqual(next.continues_job_id, asked, `${label}: the next message still goes with the question`);
    else assert.ok(!("continues_job_id" in next), `${label}: the next message goes alone`);
    assert.strictEqual(saved.job.continuesJobId, asked, `${label}: the saved operation keeps the question`);
  }
  // The server refuses the question, but the page unloads before that answer. A refused message has no job, so the
  // lookup answers 404 and the question stays open; the next message gets the refusal, and the one after goes alone.
  resetBasis();
  await send("size not correct", { result: QUESTION });
  const refusedQuestion = lastJobId();
  await sendThenReload("5 m wide", "starting", { blocked: BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE }, { read: NOT_FOUND });
  assert.strictEqual(sent[sent.length - 1].continues_job_id, refusedQuestion);
  assert.strictEqual(state.basisChat.completionNotice.kind, "error");
  assert.strictEqual(state.basisChat.completionNotice.continuation && state.basisChat.completionNotice.continuation.jobId, refusedQuestion,
    "a refusal the page never read closed the question");
  request = await send("5 m wide please", { blocked: BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE });
  assert.strictEqual(request.continues_job_id, refusedQuestion);
  assert.strictEqual(state.basisChat.completionNotice.message, BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE + " Code: NEEDS_INPUT.");
  assert.strictEqual(state.basisChat.completionNotice.continuation, undefined, "a refused question stays open after a reload");
  request = await send("Feature wall 5m W x 3m H", { result: ANSWER });
  assert.ok(!("continues_job_id" in request), "a refused question is sent again after a reload");
  // A message that is not a reply saves no question, and resuming it carries none.
  resetBasis();
  let reloaded = await sendThenReload("size not correct", "running", { result: QUESTION });
  assert.ok(!("continuesJobId" in reloaded.job), "a first message saved a question");
  assert.strictEqual(state.basisChat.completionNotice.kind, "clarification");
  const resumedQuestion = lastJobId();
  request = await send("5 m wide", { result: ANSWER });
  assert.strictEqual(request.continues_job_id, resumedQuestion, "a question asked across a reload is replied to");

  // 9. Saved operation shape: one optional question job id. An operation saved by the earlier build (no key)
  // still restores and resumes with no question; a malformed id or any other key is refused like any invalid
  // saved authority, so the resume never runs on it.
  resetBasis();
  await send("size not correct", { result: QUESTION });
  reloaded = await sendThenReload("5 m wide", "running", { status: "failed", result: FAILED }, { edit: (job) => { delete job.continuesJobId; } });
  assert.strictEqual(state.basisChat.completionNotice.kind, "error");
  assert.strictEqual(state.basisChat.completionNotice.continuation, undefined, "an old saved operation invented a question");
  request = await send("5 m wide please", { result: ANSWER });
  assert.ok(!("continues_job_id" in request), "an old saved operation sent a question");
  resetBasis();
  await send("size not correct", { result: QUESTION });
  const shapeQuestion = lastJobId();
  reloaded = await sendThenReload("5 m wide", "running", { result: ANSWER });
  const oldOperation = { ...reloaded.job };
  delete oldOperation.continuesJobId;
  assert.strictEqual(canonicalBasisChatOperation(oldOperation).continuesJobId, undefined);
  assert.strictEqual(canonicalBasisChatOperation({ ...oldOperation, continuesJobId: shapeQuestion }).continuesJobId, shapeQuestion);
  for (const [name, operation] of [
    ["path-like id", { ...oldOperation, continuesJobId: "../job" }],
    ["short id", { ...oldOperation, continuesJobId: "job-abc" }],
    ["id with a space", { ...oldOperation, continuesJobId: "job-abcdefgh ij" }],
    ["prefix before a valid id", { ...oldOperation, continuesJobId: `x${shapeQuestion}` }],
    ["array holding a valid id", { ...oldOperation, continuesJobId: [shapeQuestion] }],
    ["number", { ...oldOperation, continuesJobId: 42 }],
    ["null", { ...oldOperation, continuesJobId: null }],
    ["empty", { ...oldOperation, continuesJobId: "" }],
    ["whole continuation", { ...oldOperation, continuesJobId: { jobId: shapeQuestion, origin: oldOperation.proposalOrigin } }],
    ["unknown key", { ...oldOperation, continuesJobId: shapeQuestion, continuation: shapeQuestion }],
  ]) {
    assert.throws(() => canonicalBasisChatOperation(operation), TypeError, name);
    assert.strictEqual(normalizeActiveJob(operation, { restoring: true }), null, name);
  }

  process.stdout.write(JSON.stringify({ ok: true, sends: sent.length }));
})().catch((error) => {
  process.stderr.write(String(error && error.stack || error));
  process.exit(1);
});
