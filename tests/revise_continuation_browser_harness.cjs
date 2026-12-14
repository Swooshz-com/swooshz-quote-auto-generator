// #430 R3: the browser sends a Re reply with the AI's open question only while that question is the latest
// result on the same basis. Real app.js Re functions; the server, timers and DOM are synthetic stand-ins.
const fs = require("fs");
const assert = require("assert");
const source = fs.readFileSync("webapp/static/app.js", "utf8");

// Names this slice adds may be missing on an older app.js; the scenarios then fail on behaviour, not on a name.
const ADDED = new Set(["canonicalBasisChatContinuation", "currentBasisChatContinuation", "BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE"]);
function extract(name) {
  let start = source.indexOf(`function ${name}(`);
  if (start < 0 && ADDED.has(name)) return "";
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
  if (start < 0 && ADDED.has(name)) return `const ${name} = "I could not use that question any more. Please send the full change in one message.";`;
  assert.ok(start >= 0, `Missing const ${name}`);
  return source.slice(start, source.indexOf(";\n", start) + 1);
}

let basisChatRuntimeAuthority = null;
const state = {
  browserRecoveryScope: "scope-r3",
  quoteSessionId: "quote-r3-synthetic",
  outputRevision: 2,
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
function syncControlStates() {}
function saveSessionState() {}
function appendBasisChatMessage() {}
function appendBasisChatTyping() { return null; }
function startElapsedTimer() {}
function stopElapsedTimer() {}
function removeBasisChatTyping() {}
function resetBasisChatProposal() { state.basisChat.proposal = null; }
function canStartAnalysis() { return true; }
function buildPayload() { return { quote_session: { session_id: state.quoteSessionId } }; }
function normalizeActiveJob() { return null; }
async function delay() {}
let counter = 0;
function token() { counter += 1; return `r3proof${String(counter).padStart(4, "0")}`; }
function newClientJobId() { return `job-${token()}`; }
function newClientOperationId() { return `operation-${token()}`; }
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
  "ACTIVE_JOB_CLOCK_SKEW_MS", "BASIS_CHAT_PROPOSAL_ORIGIN_VERSION", "BASIS_CHAT_LINEAGE_VERSION", "BASIS_CHAT_OPERATION_VERSION",
  "BASIS_CHAT_AUTHORITY_MAX_DEPTH", "BASIS_CHAT_AUTHORITY_MAX_NODES", "FINAL_JOB_STATUSES", "GENERIC_FAILURE_MESSAGE",
  "BASIS_CHAT_REPLY_UNUSABLE_CODE", "BASIS_CHAT_REPLY_UNUSABLE_MESSAGE", "BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE",
].map(extractConst).join("\n").replace(/^const /gm, "var "));
eval(source.slice(source.indexOf("const BASIS_CHAT_ADMISSION_MESSAGES"), source.indexOf("]);", source.indexOf("const BASIS_CHAT_ADMISSION_MESSAGES")) + 3).replace(/^const /, "var "));
eval([
  "basisChatRuntimeToken", "basisChatRuntimeTokenIsCurrent", "basisChatRuntimeAuthorityMatches",
  "mintBasisChatRuntimeAuthority", "basisChatRuntimeOperationIsOwned", "bindBasisChatRuntimeOperation",
  "revokeBasisChatRuntimeAuthority", "renderBasisChatBusyControls",
  "basisChatAuthorityRecordKeys", "detachedBasisChatAuthorityValue", "recursivelyFreezeBasisChatAuthority",
  "basisChatAuthorityStrictEqual", "basisChatRequireExactKeys", "admittedBasisChatSections",
  "admittedBasisChatMap", "canonicalBasisChatSelector", "rawBasisChatTarget",
  "canonicalBasisChatProposalOrigin", "currentBasisChatAuthority", "basisChatProposalOrigin",
  "basisChatOriginIsCurrent", "canonicalBasisChatLineage", "newBasisChatLineage", "basisChatLineageIsCurrent",
  "canonicalBasisChatAuthorityOwner", "basisChatIsoTimestamp", "canonicalBasisChatOperation",
  "basisChatOperationIsCurrent", "canonicalBasisChatJobResponse", "bindBasisChatServerOperation",
  "invalidateBasisChatAuthority", "installBasisChatOwner", "completeBasisChatOwner", "finishBasisChatNotice",
  "basisChatProposalAlias", "setBasisChatBusy", "canonicalTargetOnlyBasisChatProposal", "setBasisChatProposal",
  "normalizeServerBasisChatProposal", "pollBasisChatOperation", "buildAiBasisChatResponse", "handleBasisChatSubmit",
  "basisChatPayload", "basisChatFriendlyError", "genericFailureMessage", "errorReferenceFrom",
  "canonicalBasisChatContinuation", "canonicalBasisChatCompletionNotice", "currentBasisChatContinuation",
  "basisChatBrowserSnapshot", "restoreBasisChatTransientAuthority",
].map(extract).join("\n"));
if (typeof currentBasisChatContinuation !== "function") var currentBasisChatContinuation = () => null;

const QUESTION = { status: "answered", type: "clarification", source: "synthetic", question: "What size should the wall be?" };
const ANSWER = { status: "answered", type: "answer", source: "synthetic", answer: "4m x 3m is 12 sqm." };
const UNUSABLE = { status: "failed", failure_code: BASIS_CHAT_REPLY_UNUSABLE_CODE, error_reference: "ERR-0A1B2C3D",
  errors: ["The AI reply could not be used. Reference: ERR-0A1B2C3D."] };

async function send(text, outcome) {
  outcomes.push(outcome);
  elements.basisChatPrompt.value = text;
  await handleBasisChatSubmit({ preventDefault() {} });
  assert.strictEqual(outcomes.length, 0, "every queued reply was used");
  return sent[sent.length - 1];
}
function lastJobId() { return [...pending.values()].pop().jobId; }
function resetBasis() {
  state.quoteBasisSections[0].lines[1].text = "White hinged door";
  state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
  state.quoteSessionId = "quote-r3-synthetic";
  invalidateBasisChatAuthority();
}

(async () => {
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
  request = await send("5 m wide", { status: "failed", result: UNUSABLE });
  assert.strictEqual(request.continues_job_id, open);
  assert.strictEqual(state.basisChat.completionNotice.kind, "error");
  request = await send("5 m wide please", { blocked: BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE });
  assert.strictEqual(request.continues_job_id, open);
  assert.strictEqual(state.basisChat.completionNotice.message, BASIS_CHAT_CONTINUATION_REFUSED_MESSAGE);
  assert.strictEqual(state.basisChat.completionNotice.continuation, undefined);
  request = await send("Feature wall 5m W x 3m H", { result: ANSWER });
  assert.ok(!("continues_job_id" in request), "a refused question is not sent again");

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

  process.stdout.write(JSON.stringify({ ok: true, sends: sent.length }));
})().catch((error) => {
  process.stderr.write(String(error && error.stack || error));
  process.exit(1);
});
