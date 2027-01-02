const fs = require('fs');
// The tab's recovery acknowledgement (#209) is covered by the rendered tab test.
// Which saves are this page's own (#209) is covered by tests/test_quote_page_saves.py and tests/test_leaving_the_page_browser.py.
const OWN_SAVES_STUB = 'var ownQuoteSaves = { page: "page-1", send: () => ({ headers: {} }), answered() {}, accepted() {}, copyWritten() {}, restore() {}, coversRestoredCopy() {}, forget() {}, unanswered: () => null, changeIsUnheard: () => false };';
const RECOVERY_ACK_STUB = "var recoveryAcknowledgedDraft = { sessionId: '', version: '', fingerprint: '' }; function rememberRecoveryAcknowledgedDraft() {} function setRecoveryAcknowledgedDraft() {} function recoveryDraftFingerprint() { return ''; }";
const assert = require('assert');
const source = fs.readFileSync('webapp/static/app.js', 'utf8');
const input = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');
function extract(name) {
  let start = source.indexOf('function ' + name + '(');
  if (source.slice(start-6,start)==='async ') start-=6;
  if (start < 0) throw new Error('Missing production function ' + name);
  const body = source.indexOf(') {', start) + 2;
  let depth = 0;
  for (let i = body; i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error('Unclosed production function ' + name);
}
// What an edit means for a list price chosen before has its own tests (tests/test_typed_prices_after_analysis.py).
const ListPriceChoices = {endWhereStaffPriced(){}};
const HeldOutput = eval('(' + source.match(/^class HeldOutput \{[^]*?^\}/m)[0] + ')');
const state = { basisConfirmed: true, outputRows: [], originalOutputRows: [], lineItems: [], quoteBasisSections: [], quoteCommercialLifecycle:'EXISTING', dashboardSearch:'restored-hidden-search',quoteSessions:[{}],dashboardStatusFilter:'all',dashboardDateFilter:'all' };
let activeOutputEditor=null;
let blockedOutputDraftSaveOptions=null;
const outputRowIdentities=new WeakMap();
const nodes = new Map();
function node() { return {value:'',textContent:'',hidden:false,querySelector(){return null;},querySelectorAll(){return [];},classList:{toggle(){},add(){},remove(){}}}; }
const elements = new Proxy({}, { get(_t,k) {if(!nodes.has(k))nodes.set(k,node());return nodes.get(k);} });
const document = { getElementById(id) {
  if (!nodes.has(id)) nodes.set(id, node());
  return nodes.get(id);
} };
function noop() {}
// The "Quote not saved" choices (#209) are covered by the rendered two-browser test.
const quoteSaveConflict={held(){return false;},report(){return false;},offerChoices(){return false;}};
// A refused save (#209 row 30) is covered by the rendered saved-changes test.
const refusedQuoteSave={hold(){},waitMs(){return 0;},joined(options){return options;},say(){}};
const QuoteSavePace = eval("(" + source.match(/^class QuoteSavePace \{[^]*?^\}/m)[0] + ")");
const markOutputRowsDirty=noop,renderOutputValidationMessages=noop,renderPricingMatches=noop,renderMatchSummary=noop,syncControlStates=noop,keepQuoteChange=noop,queueQuoteSessionDraftStateSave=noop,updateQuoteBasisCard=noop,setDownloadFiles=noop;
const resetOutputSortModeToPricingReference=noop,updateDashboardSummary=noop,ensureDashboardCustomDateDefaults=noop,syncDashboardCustomDateRangeControls=noop,renderDashboardPageControls=noop,pruneDashboardSelection=noop;
const renderDashboardSelectedPanel=noop,renderDashboardSelectionControls=noop,renderDashboardLoadingModal=noop;
const GENERIC_FAILURE_MESSAGE="Synthetic failure",blockedStepMessage={refresh:noop};
// Codes on messages have their own test (tests/test_error_codes.py); here a message is only its words.
const withErrorCode=text=>text;
function dashboardSessionCard(){return "";}
// How the list is drawn has its own test on the real page (tests/test_phone_quote_actions_browser.py).
const quoteInList={draw:noop};
function outputRowsValid(){return {valid:true,errors:[]};}
function outputRowsToLineItems(){return state.outputRows.map(r=>({...r}));}
function refreshOutputRowsFromLineItems(){state.outputRows=state.lineItems.map(r=>({...r,pricing_keyword:state.quoteBasisSections[0].lines[0].pricing_keyword}));}
function collectQuoteExchangeRate(){return input.fx || 2;}
function collectQuoteCurrency(){return input.currency || 'AUD';}
function quoteCommercialStateIsOwned(){return false;}
function escapeHtml(v){return String(v).replace(/&/g,'&amp;').replace(/"/g,'&quot;');}
function canonicalPricingAuthorityText(v){return String(v || '');}
function normalizeCategoryTitle(v){return v;}
function cloneQuoteBasisSections(v){return JSON.parse(JSON.stringify(v));}
function normalizePossiblePricingMatches(v){return v;}
function pricingReferenceLineText(v){return v;}
function quoteBasisFromSections(v){return {selected:v[0].lines[0].text};}
function catalogBackedPossibleMatchText(line,match){return '[ '+match.description+' ] - '+line.text;}
function buildPricingAuthority(kind,row,options={}) {return {variant:kind,price:options.price,context:{},...(options.priceCurrency?{price_currency:options.priceCurrency}: {})};}
function normalizeOutputPricingAuthority(a){return a;}
// This extracted unit harness has no admitted catalogue; live rendered tests cover trust.
function outputCatalogueBaseline(){return null;}
function currentPricingReference(){return {items:[]};}
function selectedPricingReferenceCurrency(){return 'SGD';}
function pricingReferenceCatalogItem(){return null;}
function normalizeOutputRow(row){return row;}
const PRICING_AUTHORITY_TRUSTED_VARIANTS=new Set(['manual','catalog','included']);
const DEFAULT_CURRENCY_LABEL='SGD';
function normalizeCurrencyLabel(v){return String(v).toUpperCase();}
function filteredDashboardSessions(){return state.dashboardSearch?[]:state.quoteSessions;}
function pagedDashboardSessions(v){return v;}
function dashboardPageRange(n){return {start:n?1:0,end:n};}
function dashboardDateFilterSummaryText(){return '';}
for (const name of ['normalizeBasisTag', 'currentReinclusionRows', 'withoutReincludedSelection', 'retainExcludedBasisPricingRows']) eval(extract(name));
for (const name of ['outputIsOlder','changeOutputRow','normalizeUnit','numberOrNull','formatAmount','pricingAuthorityPrice','pricingAuthorityNumber','unitPriceEditKind','roundCommercialCents','quoteFxMultiplier','convertedLineAmount','outputRowQuoteAmount','quoteUnitPriceValue','effectiveOutputUnitPrice','synchronizeOwnedOutputRowPrice','recalculateOutputRow','outputPriceAuthority','outputPriceDenomination','admittedOutputPrice','revokeOutputEditor','resumeBlockedOutputDraftSave','preserveOutputRowIdentity','outputRowIdentity','outputPricingIsDeferred','outputCellDisplayValue','outputEditorPlaceholder','outputEditorHtml','commitOutputEditor','possibleMatchPrice','applyPossiblePricingMatch','safeQuoteSessionId','renderQuoteDashboard']) eval(extract(name));
if(source.includes('function outputRowFxMultiplier('))eval(extract('outputRowFxMultiplier'));
if (input.mode==='reopen') {
  for(const variant of ['manual','catalog']) for(const denomination of variant==='catalog'?['reference']:['reference','quote']) {
    for(const price of [0,1,1.01,1e20,1e22,1.2345678901234568e22]) {
      const authority={variant,price,...(denomination==='quote'?{price_currency:'AUD'}:{})};
      const row={quantity:1,unit:'nos',description:'Synthetic canonical price',price_mode:'Priced',unit_price_override:price,pricing_authority:authority};state.outputRows=[row];
      const text=outputEditorHtml(row,0,'unit_price_override').match(/ value="([^"]*)"/)[1];
      assert(!/[eE]/.test(text));assert.equal(admittedOutputPrice(text),price);
      const editor={dataset:{outputEditorField:'unit_price_override',outputRow:'0'},value:text,isConnected:true};
      activeOutputEditor={editor,row,revision:state.outputRevision,denomination,staged:false};
      const before=JSON.stringify({rows:state.outputRows,lineItems:state.lineItems,revision:state.outputRevision});
      assert.equal(commitOutputEditor(editor),'unchanged');
      assert.equal(JSON.stringify({rows:state.outputRows,lineItems:state.lineItems,revision:state.outputRevision}),before);
    }
  }
  console.log(JSON.stringify({status:'FXUI_CANONICAL_DECIMAL_REOPEN_PASS',variants:['manual-reference','manual-quote','catalog-reference']}));
} else if (input.mode==='dispatch') {
  const vm=require('node:vm');
  (async()=>{
    for(const type of ['generate','generate_pdf','draft','basis_chat']) {
      let posts=0;const options=[];
      const c={state:{},draftFileContents:{byKey:images=>images},ownQuoteSaves:{ page: "page-1", send: () => ({ headers: {} }), answered() {}, accepted() {}, copyWritten() {}, restore() {}, coversRestoredCopy() {}, forget() {}, unanswered: () => null },blocked:true,commitActiveOutputEditor:value=>{options.push(value);return c.blocked?'blocked':'unchanged';},postJson:async()=>{posts++;return {ok:true,data:{job_id:'synthetic-job'}};}};
      vm.createContext(c);vm.runInContext(extract('startJob'),c);
      const rejected=await c.startJob(type,{},{});assert.equal(rejected.ok,false);assert.equal(rejected.data.status,'blocked');assert.equal(posts,0);assert.equal(options[0].commit,false);
      c.blocked=false;assert.equal((await c.startJob(type,{},{})).ok,true);assert.equal(posts,1);
    }
    console.log(JSON.stringify({status:'FXUI_ASYNC_DISPATCH_ADMISSION_PASS',paths:['generate','generate_pdf','draft','basis_chat'],negativePosts:0,positivePostsPerPath:1}));
  })().catch(e=>{console.error(e);process.exitCode=1;});
} else if (input.mode==='selection-ordering') {
  const vm = require('node:vm');
  const code = ['validQuoteDraftVersion', 'validPricingLedgerReceipt', 'unchangedDraftLedgerMatches', 'pricingSelectionRefusalReason', 'pricingSelectionIssue',
    'selectedCatalogueAuthorityMatches', 'pricingSelectionAcknowledgement', 'rememberPricingSelectionAcknowledgement', 'rememberSavedDraftAsAcknowledged',
    'requireQuoteDraftReopen', 'heldBecause', 'settlePricingSelection', 'currentReinclusionRows', 'normalizeBasisTag', 'ownAnswer', 'pricedRowsAreComplete', 'pricedFromOldReference', 'refreshLineItemsFromServer', 'requestLineItemPrices', 'reinclusionRowsAtLineQuantity', 'includedBasisLines', 'dropUnusableReinclusions', 'refusedReinclusions', 'withoutReincludedSelection',
    'saveQuoteSessionDraftState', 'queueQuoteSessionDraftStateSave', 'sendQueuedQuoteSave', 'mergedQuoteSessionSaveOptions',
    'clearQuoteSessionDraftSaveTimer', 'openBoxHoldsSave', 'resumeBlockedOutputDraftSave'].map(extract).join('\n')
    + '\n' + RECOVERY_ACK_STUB + '\n' + OWN_SAVES_STUB;
  const turn = () => new Promise(resolve => setImmediate(resolve));
  async function check({ inflight, outcome, queueWhileSelecting = false, blockRetry = false, replacementKind }) {
    const timers = new Map(), writes = [], releases = [], selections = [];
    let nextTimer = 0, serverRevision = 4, releasePaint, releaseSelection;
    function fireTimers() {
      const pending = [...timers.values()];
      timers.clear();
      for (const timer of pending) timer();
      return pending.length;
    }
    const c = {
      state: { quoteSessionId: 'synthetic-quote', pricingLedgerRevisions: { 'synthetic-quote': { row: 4 } },
        pricingDraftVersion: 'a'.repeat(64), lineItems: [{ price: null }], value: 1, outputRows: [], originalOutputRows: [] },
      quoteSessionDraftSaveTimer: null, quoteSessionDraftSavePromise: null, entryNotKept: null,
      browserRecoveryEpoch: 0,
      blockedOutputDraftSaveOptions: null, blocked: false, quoteSaveConflict,
      currentPricingReference: () => null, pricingReferenceAuthorityBasis: () => null, serverQuoteCommercialReviewFromResponse: () => null,
      appIsBusy: () => false, refusedQuoteSave, quoteSavePace: new QuoteSavePace(),
      waitForUiPaint: () => new Promise(resolve => { releasePaint = resolve; }),
      commitActiveOutputEditor: () => c.blocked ? 'blocked' : 'unchanged', quoteSessionDraftStateCanSave: () => true,
      saveSessionState: () => {}, currentQuoteSessionDraftState: () => ({ value: c.state.value }),
      sessionFileRecordsFromDraft: () => [], quoteSessionDraftComparisonKey: JSON.stringify,
      quoteSessionDraftIsConfirmed: () => false, safeQuoteSessionId: value => value || '',
      draftFileContents: { holdsBackList: () => false, listIsConfirmed: () => true, listIsOwed: () => false },
      ensureClientQuoteSessionId: () => c.state.quoteSessionId,
      isPlainObject: value => Boolean(value && typeof value === 'object'),
      normalizeLineItem: row => row, retainExcludedBasisPricingRows: rows => rows, withTypedPricesInOtherCurrency: rows => rows,
      pricingAuthorityPrice: authority => authority?.price ?? null,
      pendingPricingSelections: (asks = () => true) => [{ source_basis_line_id: 'row', catalog_item_id: 'item',
        expected_revision: c.state.pricingLedgerRevisions['synthetic-quote'].row }].filter(asks),
      buildLineItemNormalizePayload: () => ({ draft: c.state.value, line_items: [{ source_basis_line_id: 'row' }] }),
      saveCurrentQuoteSession: async options => {
        writes.push({ draft: options.draftState.value, generated: options.quoteGenerated });
        await new Promise(resolve => releases.push(resolve));
        c.state.pricingLedgerRevisions['synthetic-quote'].row = ++serverRevision;
        return { session_id: c.state.quoteSessionId };
      },
      postJson: async (url, payload, { isCurrent }) => {
        assert.equal(url, '/api/quote-sessions/pricing-selections');
        selections.push({ draft: payload.draft, expected: payload.pricing_selections[0].expected_revision });
        await new Promise(resolve => { releaseSelection = resolve; });
        if (!isCurrent()) return { ok: false, status: 409, data: { status: 'conflict', request_superseded: true } };
        if (selections[0].expected !== serverRevision) return { ok: false, status: 409, data: { status: 'conflict' } };
        if (outcome === 'failed') return { ok: false, status: 503, data: { status: 'failed' } };
        return { ok: true, status: 200, data: { status: 'normalized',
          line_items: [{ source_basis_line_id: 'row', price: 12, pricing_authority: { variant: 'catalog', catalog_item_id: 'item', price: 12 } }],
          selections: [{ source_basis_line_id: 'row', status: 'selected' }],
          quote_session: { session_id: 'synthetic-quote', draft_version: 'b'.repeat(64),
            pricing_ledger: { revision: 8, rows: { row: ++serverRevision } } } } };
      },
      window: { setTimeout: fn => { timers.set(++nextTimer, fn); return nextTimer; }, clearTimeout: id => timers.delete(id) },
    };
    vm.createContext(c);
    vm.runInContext(code, c);
    const sentSave = inflight ? c.saveQuoteSessionDraftState({ quoteGenerated: false }) : null;
    c.state.value = 2;
    c.queueQuoteSessionDraftStateSave({ quoteGenerated: false });
    assert.equal(timers.size, 1, 'the autosave must be queued before Confirm');
    const cancelledTimer = [...timers.values()][0];
    const refresh = c.refreshLineItemsFromServer({ waitForPaint: true });
    await turn();
    assert.equal(fireTimers(), 0, 'queued autosave can fire while Confirm owns selection');
    assert.equal(selections.length, 0, 'selection started before the preparing state could paint');
    const activeHold = c.quoteSessionDraftSaveTimer;
    c.clearQuoteSessionDraftSaveTimer();
    cancelledTimer();
    assert.equal(c.quoteSessionDraftSaveTimer, activeHold, 'timer cleanup disturbed the selection hold');
    releasePaint();
    await turn();
    if (sentSave) {
      assert.equal(selections.length, 0, 'Confirm sent selection before save acknowledgement');
      releases.shift()();
      await sentSave;
      await turn();
    }
    assert.deepEqual(selections, [{ draft: 2, expected: inflight ? 5 : 4 }]);
    assert.equal(writes.length, inflight ? 1 : 0, 'Confirm wrote a redundant draft before selection');
    if (queueWhileSelecting) {
      c.state.value = 3;
      c.queueQuoteSessionDraftStateSave({ quoteGenerated: true });
    }
    assert.equal(fireTimers(), 0, 'autosave can fire while selection is in flight');
    if (replacementKind === 'timer') {
      c.state.quoteSessionId = 'replacement-quote';
      c.state.pricingDraftVersion = 'c'.repeat(64);
      c.queueQuoteSessionDraftStateSave({ quoteGenerated: true });
    } else if (replacementKind === 'selection') {
      c.quoteSessionDraftSaveTimer = { kind: 'selection', sessionId: c.state.quoteSessionId, options: { quoteGenerated: true } };
    }
    const replacement = c.quoteSessionDraftSaveTimer;
    if (outcome === 'stale') serverRevision++;
    c.blocked = blockRetry;
    releaseSelection();
    const result = await refresh;
    if (replacementKind) {
      assert.equal(result.data.request_superseded, true);
      assert.equal(c.quoteSessionDraftSaveTimer, replacement, 'stale selection cleared the replacement slot');
      assert.deepEqual(replacement.options, { quoteGenerated: true }, 'stale selection restored its own options');
      assert.equal(timers.size, replacementKind === 'timer' ? 1 : 0);
      assert.equal(writes.length, 0);
    } else if (outcome === 'selected') {
      assert.equal(result.ok, true);
      assert.equal(c.state.lineItems[0].price, 12);
      assert.equal(c.state.pricingLedgerRevisions['synthetic-quote'].row, serverRevision);
      assert.equal(timers.size, 0, 'selected draft was scheduled for a duplicate save');
    } else if (outcome === 'stale') {
      assert.equal(result.status, 409);
      assert.equal(c.state.lineItems[0].price, null);
      assert.equal(c.state.pricingLedgerRevisions['synthetic-quote'].row, 4);
      assert.equal(timers.size, 0, 'stale local draft can overwrite the newer server revision');
    } else {
      assert.equal(result.status, 503);
      c.blocked = false;
      c.resumeBlockedOutputDraftSave();
      // The answer does not say whether the choices were saved: the next save goes on from them when they were (#209), so
      // nothing is held and what was waiting is saved.
      assert.equal(c.state.pricingDraftVersion, 'a'.repeat(64), 'an unread answer keeps the version the page works from');
      assert.equal(c.state.value, queueWhileSelecting ? 3 : 2, 'retain local edits');
      const sent = fireTimers();
      await turn();
      assert.equal(sent, 1, 'the kept change is saved once');
      assert.deepEqual(writes.map(write => write.draft), [c.state.value]);
      releases.shift()();
    }
  }
  (async () => {
    await check({ outcome: 'selected' });
    await check({ inflight: true, outcome: 'selected' });
    await check({ outcome: 'stale' });
    await check({ outcome: 'failed' });
    await check({ outcome: 'failed', queueWhileSelecting: true, blockRetry: true });
    await check({ outcome: 'failed', replacementKind: 'timer' });
    await check({ outcome: 'failed', replacementKind: 'selection' });
    console.log(JSON.stringify({ status: 'CONFIRM_DRAFT_ORDERING_PASS' }));
  })().catch(error => { console.error(error); process.exitCode = 1; });
} else if (input.mode==='temporal') {
  const vm=require('node:vm');
  const code=['saveQuoteSessionDraftState','queueQuoteSessionDraftStateSave','sendQueuedQuoteSave','mergedQuoteSessionSaveOptions','clearQuoteSessionDraftSaveTimer','openBoxHoldsSave','resumeBlockedOutputDraftSave'].map(extract).join('\n')+'\n'+OWN_SAVES_STUB;
  function carrier() {
    const writes=[],releases=[],timers=new Map();let timerId=0;
    const c={state:{quoteSessionId:'session-a',value:1,basisConfirmed:true,outputRows:[{}]},quoteSessionDraftSavePromise:null,quoteSessionDraftSaveTimer:null,entryNotKept:null,blockedOutputDraftSaveOptions:null,blocked:false,Promise,JSON,Number,
      appIsBusy:()=>false,sayOpenPriceBox:noop,blockedStepMessage:{refresh:noop},refusedQuoteSave,ListPriceChoices,quoteSavePace:new QuoteSavePace(),
      commitActiveOutputEditor:()=>c.blocked?'blocked':'unchanged',quoteSessionDraftStateCanSave:()=>true,saveSessionState:()=>{},
      currentQuoteSessionDraftState:()=>({value:c.state.value}),sessionFileRecordsFromDraft:()=>[],quoteSessionDraftComparisonKey:JSON.stringify,
      ensureClientQuoteSessionId:()=>c.state.quoteSessionId,safeQuoteSessionId:v=>v,quoteSessionDraftIsConfirmed:()=>false,draftFileContents:{holdsBackList:()=>false,listIsConfirmed:()=>true,listIsOwed:()=>false},
      saveCurrentQuoteSession:async options=>{writes.push(JSON.parse(JSON.stringify(options.draftState)));await new Promise(r=>releases.push(r));return {session_id:c.state.quoteSessionId};},
      window:{setTimeout:fn=>{timers.set(++timerId,fn);return timerId;},clearTimeout:id=>timers.delete(id)}};
    vm.createContext(c);vm.runInContext(code,c);return {c,writes,releases,timers};
  }
  (async()=>{
    for(const explicit of [false,true]) {
      const {c,writes,releases}=carrier();const first=c.saveQuoteSessionDraftState();
      const second=c.saveQuoteSessionDraftState(explicit?{draftState:{value:7}}:{});c.state.value=8;
      assert.deepEqual(writes,[{value:1}]);releases.shift()();await first;
      for(let i=0;i<5&&!releases.length;i++)await Promise.resolve();
      assert.deepEqual(writes,[{value:1},{value:explicit?7:8}]);releases.shift()();await second;
      assert.equal(c.state.value,8,'Late save completion cannot overwrite current editor/row state');
    }
    {
      const {c,writes,releases}=carrier();const first=c.saveQuoteSessionDraftState();const second=c.saveQuoteSessionDraftState();
      c.state.quoteSessionId='session-b';releases.shift()();await first;assert.equal(await second,null);assert.equal(writes.length,1);
    }
    {
      const {c,writes,releases,timers}=carrier();c.queueQuoteSessionDraftStateSave();c.state.value=9;c.queueQuoteSessionDraftStateSave();
      assert.equal(timers.size,1);const fn=[...timers.values()][0];timers.clear();fn();assert.deepEqual(writes,[{value:9}]);releases.shift()();
      c.blocked=true;c.queueQuoteSessionDraftStateSave();assert.equal(await c.saveQuoteSessionDraftState(),null);assert.equal(timers.size,0);assert.equal(writes.length,1);
    }
    {
      const {c,writes,releases,timers}=carrier();c.queueQuoteSessionDraftStateSave();c.state.value=12;c.blocked=true;
      const fn=[...timers.values()][0];timers.clear();fn();assert.equal(writes.length,0);assert.ok(c.blockedOutputDraftSaveOptions);
      c.blocked=false;c.resumeBlockedOutputDraftSave();assert.equal(timers.size,1);
      const resumed=[...timers.values()][0];timers.clear();resumed();assert.deepEqual(writes,[{value:12}]);releases.shift()();
    }
    console.log(JSON.stringify({status:'FXUI_R05_R10_TEMPORAL_PASS',cases:['coalesced timer','explicit queued snapshot','ordinary recapture','session replacement','late completion','invalid pending editor','blocked timer resumed after cancel']}));
  })().catch(e=>{console.error(e);process.exitCode=1;});
} else if (input.mode==='output-debounce') {
  // #517 row C: the Output price edit's draft-save debounce on a fake clock, with no wall-clock wait.
  // Enter commits, the render fires the nested change/focusout a browser sends for the replaced
  // editor, and timers fire only by hand. Each queue call is recorded with its timer, the timer's
  // delay, the output revision and the commit nesting depth, so a nested commit can never pass as
  // the user's commit and a debounce without a delay cannot pass as one.
  const vm=require('node:vm');
  // Negative controls: each mutant must make this check fail (tests/test_owner_uat_contract.py).
  const mutants={
    'queue-keeps-old-timer':['queueQuoteSessionDraftStateSave','mergedQuoteSessionSaveOptions(clearQuoteSessionDraftSaveTimer(), options)','mergedQuoteSessionSaveOptions(null, options)'],
    'commit-saves-without-debounce':['commitOutputEditor','queueQuoteSessionDraftStateSave({ quoteGenerated: true });','saveQuoteSessionDraftState({ quoteGenerated: true });'],
    'debounce-delay-zero':['queueQuoteSessionDraftStateSave',': 650,',': 0,'],
  };
  // The product's draft-save debounce for a commit that names no delay of its own.
  const DEBOUNCE_MS=650;
  const names=['outputIsOlder','changeOutputRow','normalizeUnit','numberOrNull','formatAmount','pricingAuthorityPrice','pricingAuthorityNumber','unitPriceEditKind','roundCommercialCents','quoteFxMultiplier','convertedLineAmount','outputRowQuoteAmount','quoteUnitPriceValue','effectiveOutputUnitPrice','synchronizeOwnedOutputRowPrice','recalculateOutputRow','outputPriceAuthority','outputPriceDenomination','admittedOutputPrice','revokeOutputEditor','openBoxHoldsSave','resumeBlockedOutputDraftSave','preserveOutputRowIdentity','outputRowIdentity','outputPricingIsDeferred','normalizeBasisTag','currentReinclusionRows','withoutReincludedSelection','retainExcludedBasisPricingRows','revisionNumber','markOutputRowsDirty','commitOutputEditor','handleOutputEditorCommit','commitActiveOutputEditor','unusedCurrencyReason','queueQuoteSessionDraftStateSave','sendQueuedQuoteSave','clearQuoteSessionDraftSaveTimer','mergedQuoteSessionSaveOptions','saveQuoteSessionDraftState'];
  if(source.includes('function outputRowFxMultiplier('))names.push('outputRowFxMultiplier');
  const code=names.map(name=>{
    let text=extract(name);
    const mutant=mutants[input.mutant];
    if(mutant&&mutant[0]===name){
      if(text.split(mutant[1]).length!==2)throw new Error('Mutant target missing: '+input.mutant);
      text=text.replace(mutant[1],mutant[2]);
    }
    return text;
  }).join('\n')+'\n'+RECOVERY_ACK_STUB+'\n'+OWN_SAVES_STUB;
  if(input.mutant&&!mutants[input.mutant])throw new Error('Unknown mutant: '+input.mutant);
  const timers=new Map(),delays=new Map(),writes=[],queued=[];let nextTimer=0,depth=0,nested=[];
  const turn=()=>new Promise(resolve=>setImmediate(resolve));
  function fireTimers(){const pending=[...timers.values()];timers.clear();for(const timer of pending)timer();return pending.length;}
  const c={
    state:{outputRows:[],lineItems:[],quoteBasisSections:[],outputRevision:0,quoteSessionId:'synthetic-quote',basisConfirmed:true,pricingDraftVersion:'a'.repeat(64)},
    activeOutputEditor:null,blockedOutputDraftSaveOptions:null,entryNotKept:null,committedOutputCurrency:'',outputRowIdentities:new WeakMap(),
    quoteSessionDraftSaveTimer:null,quoteSessionDraftSavePromise:null,browserRecoveryEpoch:0,quoteSaveConflict,Promise,JSON,
    appIsBusy:()=>false,sayOpenPriceBox:noop,blockedStepMessage:{refresh:noop},refusedQuoteSave,ListPriceChoices,quoteSavePace:new QuoteSavePace(),
    buildPricingAuthority,normalizeOutputPricingAuthority,collectQuoteExchangeRate:()=>1,collectQuoteCurrency:()=>'SGD',quoteCommercialStateIsOwned,
    outputCatalogueBaseline,currentPricingReference,selectedPricingReferenceCurrency,pricingReferenceCatalogItem,normalizeOutputRow,PRICING_AUTHORITY_TRUSTED_VARIANTS,
    DEFAULT_CURRENCY_LABEL,normalizeCurrencyLabel,canonicalPricingAuthorityText,outputRowsValid,
    outputRowsToLineItems:()=>c.state.outputRows.map(row=>({...row})),
    updateDownloadButton:noop,renderOutputValidationMessages:noop,renderMatchSummary:noop,syncControlStates:noop,saveSessionState:noop,
    quoteCurrencyControlValue:()=>'',quoteSessionDraftStateCanSave:()=>true,sessionFileRecordsFromDraft:()=>[],
    quoteSessionDraftComparisonKey:JSON.stringify,quoteSessionDraftIsConfirmed:()=>false,
    draftFileContents:{holdsBackList:()=>false,listIsConfirmed:()=>true,listIsOwed:()=>false},safeQuoteSessionId:value=>value||'',ensureClientQuoteSessionId:()=>c.state.quoteSessionId,
    currentQuoteSessionDraftState:()=>({prices:c.state.outputRows.map(row=>c.pricingAuthorityPrice(c.outputPriceAuthority(row))),outputRevision:c.state.outputRevision}),
    saveCurrentQuoteSession:async options=>{writes.push(JSON.parse(JSON.stringify(options.draftState)));return {session_id:c.state.quoteSessionId};},
    // The render replaces the focused editor; a browser then sends change and focusout to it.
    renderPricingMatches:()=>{
      const editor=c.renderingEditor;if(!editor||depth!==1)return;c.renderingEditor=null;
      nested.push(c.handleOutputEditorCommit({type:'change',target:editor,relatedTarget:null}));
      nested.push(c.handleOutputEditorCommit({type:'focusout',target:editor,relatedTarget:null}));
      nested.push(c.commitOutputEditor(editor));
    },
    window:{setTimeout:(fn,delay)=>{timers.set(++nextTimer,fn);delays.set(nextTimer,delay);return nextTimer;},clearTimeout:id=>timers.delete(id)},
  };
  vm.createContext(c);vm.runInContext(code,c);
  const realCommit=c.commitOutputEditor,realQueue=c.queueQuoteSessionDraftStateSave;
  c.commitOutputEditor=(...args)=>{depth++;try{return realCommit(...args);}finally{depth--;}};
  c.queueQuoteSessionDraftStateSave=(...args)=>{
    const entry={depth,revision:c.state.outputRevision};queued.push(entry);
    const result=realQueue(...args);entry.timer=c.quoteSessionDraftSaveTimer?.id??null;entry.delay=delays.get(entry.timer);return result;
  };
  function priceEditor(value){
    const editor={value,isConnected:true,dataset:{outputEditorField:'unit_price_override',outputRow:'0'}};
    const group={contains:node=>node===editor,querySelector:()=>editor};
    editor.closest=selector=>selector==='.output-unit-price-editor'?group:selector==='[data-output-editor-field]'?editor:null;
    const row=c.state.outputRows[0];
    c.activeOutputEditor={editor,row,revision:c.state.outputRevision,denomination:c.outputPriceDenomination(row),staged:false};
    return editor;
  }
  function enter(editor){nested=[];c.renderingEditor=editor;return c.commitOutputEditor(editor);}
  (async()=>{
    c.state.outputRows=[{quantity:2,unit:'nos',description:'Synthetic debounce row',price_mode:'Priced',unit_price_override:100,pricing_authority:{variant:'manual',price:100}}];
    const first=priceEditor('120');
    assert.equal(enter(first),'committed');
    assert.equal(nested.length,3,'the render fired the nested events');
    assert.equal(nested[2],'unchanged','a nested commit during render must not commit again');
    const firstRevision=c.state.outputRevision;
    assert.equal(writes.length,0,'no save before the debounce timer fires');
    assert.deepEqual(queued.map(q=>[q.depth,q.revision]),[[1,firstRevision]],'only the Enter commit queues a save');
    assert.equal(timers.size,1,'one live draft-save timer after the first commit');
    assert.equal(queued[0].delay,DEBOUNCE_MS,'the Enter commit queues its save with the 650 ms debounce');
    const second=priceEditor('130');
    assert.equal(enter(second),'committed');
    assert.equal(nested.length,3,'the render fired the nested events');
    assert.equal(nested[2],'unchanged','a nested commit during render must not commit again');
    const secondRevision=c.state.outputRevision;
    assert.equal(writes.length,0,'no save before the debounce timer fires');
    assert(secondRevision>firstRevision,'each commit moves the output revision');
    assert.deepEqual(queued.map(q=>[q.depth,q.revision]),[[1,firstRevision],[1,secondRevision]],'only the Enter commits queue saves');
    assert.equal(timers.size,1,'one live draft-save timer after the second commit');
    assert.deepEqual([...timers.keys()],[queued[1].timer],'the live timer is the last commit\'s timer');
    assert.equal(queued[1].delay,DEBOUNCE_MS,'the Enter commit queues its save with the 650 ms debounce');
    assert.equal(fireTimers(),1);
    for(let i=0;i<5&&!writes.length;i++)await turn();
    assert.deepEqual(writes,[{prices:[130],outputRevision:secondRevision}],'the one save carries the last revision\'s price');
    await turn();
    assert.equal(fireTimers(),0,'no second save is left queued');
    assert.equal(writes.length,1);
    assert.equal(c.quoteSessionDraftSavePromise,null,'the save finished');
    console.log(JSON.stringify({status:'OUTPUT_EDIT_DEBOUNCE_PASS',queued:queued.length,saves:writes.length,nested:nested.length,delays:queued.map(q=>q.delay)}));
  })().catch(e=>{console.error(e);process.exitCode=1;});
} else if (input.mode==='fx') {
  const row={quantity:3,unit:'nos',description:'Synthetic manual row',price_mode:'Priced',unit_price_override:100,pricing_authority:{variant:'manual',price:100}};
  state.outputRows=[row];
  assert(outputEditorHtml(row,0,'unit_price_override').includes('value="100"'),'Reference editor must retain source denomination');
  const editor={dataset:{outputEditorField:'unit_price_override',outputRow:'0'},value:'1',isConnected:true};
  activeOutputEditor={editor,row,revision:state.outputRevision,denomination:'reference',staged:false};
  assert.strictEqual(commitOutputEditor(editor),'committed');
  assert.strictEqual(outputCellDisplayValue(state.outputRows[0],'unit_price_override'),'1.00');
  assert.strictEqual(outputCellDisplayValue(state.outputRows[0],'quoted_unit_price'),formatAmount(input.fx));
  assert.strictEqual(outputCellDisplayValue(state.outputRows[0],'amount'),formatAmount(3*input.fx));
  const reference=state.outputRows[0];
  const override={dataset:{outputEditorField:'unit_price_override',outputRow:'0'},value:'1',isConnected:true};
  activeOutputEditor={editor:override,row:reference,revision:state.outputRevision,denomination:'quote',staged:true};
  assert.strictEqual(commitOutputEditor(override),'committed');
  assert.strictEqual(commitOutputEditor(override),'unchanged');
  assert.strictEqual(outputCellDisplayValue(state.outputRows[0],'quoted_unit_price'),'1.00');
  assert.strictEqual(outputCellDisplayValue(state.outputRows[0],'amount'),'3.00');
  for(const invalid of ['', '-1','no','1.005','1.00000000000000000001','9007199254740993']) assert.strictEqual(admittedOutputPrice(invalid),null,invalid);
  assert.strictEqual(admittedOutputPrice('1.000'),1);
  assert.strictEqual(admittedOutputPrice('0'),0);
  assert.strictEqual(admittedOutputPrice('10000000000000000000000'),1e22);
  assert.strictEqual(admittedOutputPrice('0.10000000000000000000'),.1);
  assert.strictEqual(convertedLineAmount({quantity:3,unitPrice:1.01,rate:1.37,basisAmount:3.03}),4.14); // 1.01 x 1.37 = 1.3837, shown as 1.38
  assert.strictEqual(roundCommercialCents(.1,1.15),.12);
  console.log(JSON.stringify(state.outputRows[0]));
} else if (input.mode==='alignment') {
  const sectionTitleKey=(value)=>String(value||'').toLowerCase();
  const normalizeQuoteBasisTitle=(value)=>value;
  const currentPricingReference=()=>null;
  const outputRowCoversBasisLine=()=>true;
  eval(extract('outputRowSectionMatchesBasis'));
  eval(extract('outputRowBasisMatchRank'));
  const entry={section:{title:'Imported reference heading'},line:{id:'basis-row',source_line_item_id:'source-row',pricing_keyword:'selected-item'}};
  const ownedIds=new Set(['basis-row','source-row','other-row']);
  for(const variant of ['catalog','manual','included','historical']) {
    const row={section:'Canonical catalogue category',source_basis_line_id:'source-row',pricing_keyword:'selected-item',pricing_authority:{variant}};
    assert.strictEqual(outputRowBasisMatchRank(row,entry,ownedIds,new Set(['source-row'])),4,'Stable source identity must survive a catalogue section change');
    assert.strictEqual(outputRowBasisMatchRank(row,entry,ownedIds,new Set()),0,'A non-unique source identity must not cross sections');
    assert.strictEqual(outputRowBasisMatchRank({...row,source_basis_line_id:'other-row'},entry,ownedIds),0,'Another owned row must never transfer by keyword');
    assert.strictEqual(outputRowBasisMatchRank({...row,source_basis_line_id:''},entry,ownedIds),0,'An unidentified row must remain section-scoped');
    assert.strictEqual(outputRowBasisMatchRank({...row,source_basis_line_id:'unrelated-row'},entry,ownedIds),0,'An unrelated row must remain section-scoped');
  }
  const normalizeQuoteBasisSections=(sections)=>sections;
  const quoteBasisOutputEntries=(sections)=>sections.flatMap((section)=>(section.lines||[]).map((line)=>({section,line})));
  const inheritBasisOutputFieldsForEntry=(row)=>row;
  const outputRowFromBasisEntry=({line})=>({source_basis_line_id:line.id});
  eval(extract('outputRowsAlignedToBasis'));
  const row={section:'Canonical catalogue category',source_basis_line_id:'source-row',pricing_authority:{variant:'catalog'}};
  state.quoteBasisSections=[{...entry.section,lines:[entry.line]}];
  assert.strictEqual(outputRowsAlignedToBasis([row])[0],row,'Unique basis and generated source IDs preserve the admitted row');
  state.quoteBasisSections=[{...entry.section,lines:[entry.line,{...entry.line,id:'duplicate-basis-row'}]}];
  assert(outputRowsAlignedToBasis([row]).every((output)=>!output.pricing_authority),'Duplicate basis source IDs must not cross sections');
  state.quoteBasisSections=[{...entry.section,lines:[entry.line]}];
  assert(outputRowsAlignedToBasis([row,{...row}]).every((output)=>!output.pricing_authority),'Duplicate generated source IDs must not cross sections');
  state.quoteBasisSections=[{...entry.section,lines:[{...entry.line,id:'source-row'}]}];
  assert.strictEqual(outputRowsAlignedToBasis([row])[0],row,'Repeating the same ID within one basis line is one owner');
  console.log(JSON.stringify({status:'STABLE_ROW_SECTION_ALIGNMENT_PASS'}));
} else if (input.mode==='selection') {
  state.lineItems=[input.row];state.outputRows=[{...input.row}];
  const line={...input.line,tag:'Custom',custom_pricing:true,possible_pricing_matches:[input.match]};
  delete line.pricing_keyword;state.quoteBasisSections=[{id:'selected',lines:[line]}];
  applyPossiblePricingMatch('selected',0,0);
  assert.strictEqual(state.lineItems[0].pricing_keyword,'','A UI selection must not stamp an unbound selector into authoritative lineItems');
  assert.strictEqual(state.outputRows.length,0,'Old pricing output must invalidate until server admission');
  console.log(JSON.stringify({line_items:state.lineItems,quote_basis_sections:state.quoteBasisSections}));
} else if(input.mode==='dashboard') {
  renderQuoteDashboard();
  assert.strictEqual(elements.dashboardSearchInput.value,'restored-hidden-search','Visible search must reflect restored filtering state');
  console.log('{}');
}
