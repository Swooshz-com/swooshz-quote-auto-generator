const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const input = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');
const source = fs.readFileSync(input.source || 'webapp/static/app.js', 'utf8');
function extract(name) {
  const declaration = new RegExp('(?:async )?function ' + name + '\\(').exec(source);
  assert(declaration, 'Missing production function ' + name);
  const start = declaration.index;
  const body = source.indexOf(') {', start) + 2;
  let depth = 0;
  for (let i = body; i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw Error('Unclosed production function');
}
const clone = value => JSON.parse(JSON.stringify(value));
// Every way Use reference price can refuse a live row, and the message that row then shows.
const refusals = {
  noEditor:'Row 2: This row changed before its reference price was used. Choose Use reference price again.',
  staleEditor:'Row 2: This row changed before its reference price was used. Choose Use reference price again.',
  otherCell:'Row 2: This row changed before its reference price was used. Choose Use reference price again.',
  noReference:'Row 2: No catalogue price in the current pricing reference matches this row. Enter its price instead.',
  duplicate:'Row 2: This row is not linked to exactly one Quote Basis line, so its reference price cannot be confirmed. Enter its price instead.',
  missingRowId:'Row 2: This row is not linked to exactly one Quote Basis line, so its reference price cannot be confirmed. Enter its price instead.',
  noAuthority:"Row 2: The catalogue item no longer matches this row's section, description or unit. Enter its price instead.",
};
const beforeVersion = 'a'.repeat(64);
const savedVersion = 'b'.repeat(64);
const selectedVersion = 'c'.repeat(64);
async function run(test = {}) {
  const row = clone(input.row || {source_basis_line_id:'selected-row', section:'Synthetic', description:'Synthetic panel', quantity:2, unit:'sqm', pricing_keyword:'synthetic-panel', price_mode:'Priced', pricing_authority:{variant:test.variant || 'historical'}});
  row.pricing_authority.variant = test.variant || row.pricing_authority.variant;
  const other = {source_basis_line_id:'manual-row', description:'Synthetic manual', quantity:8, unit:'nos', pricing_authority:{variant:'manual',price:45,price_currency:'SGD'}};
  const state = {quoteSessionId:'quote-selection', browserRecoveryScope:'synthetic-scope', outputRevision:5, outputRows:[other,row], lineItems:[other,row], quoteBasisSections:clone(input.sections || [{lines:[{id:'selected-row',pricing_keyword:row.pricing_keyword,tag:'Include'},{id:'removed-row',tag:'Include'}]}]), quoteCommercialSnapshot:{pricing_basis:{id:'synthetic-reference'}}, originalOutputRows:[{source_basis_line_id:'removed-row'}], pricingLedgerRevisions:{'quote-selection':{'selected-row':2}}, outputReferenceSelection:null};
  const initial = JSON.stringify({rows:state.outputRows,reset:state.originalOutputRows});
  state.pricingDraftVersion = beforeVersion;
  const calls = [], messages = [], chosen = [];
  const checkpoints = [];
  let currentReference = {id:'synthetic-reference',source:'local',digest:'synthetic-digest'};
  const editor = {isConnected:true};
  const button = {isConnected:true,dataset:{outputRow:'1'},closest:()=>({contains:value=>value===editor && !test.otherCell})};
  const c = {state,activeOutputEditor:{row,editor,revision:5},browserRecoveryEpoch:1, JSON,Number,Map,Set,Object,Array,Boolean,String,
    elements:{pricingMatchesBody:{contains:()=>true}},
    appIsBusy:()=>Boolean(state.outputReferenceSelection),
    currentBrowserRecoveryScope:()=>state.browserRecoveryScope,
    safeQuoteSessionId:value=>value,
    currentPricingReference:()=>currentReference,
    isPlainObject:value=>Boolean(value)&&typeof value==='object'&&!Array.isArray(value),
    outputCatalogueBaseline:()=>test.noReference?null:18,
    pricingReferenceCatalogItem:()=>({id:row.pricing_keyword,sale_unit_price:18}),
    outputReferenceCatalogItem:()=>({id:row.pricing_keyword,sale_unit_price:18}),
    buildPricingAuthority:(variant,value)=>({variant,price:18,catalog_item_id:value.pricing_keyword}),
    normalizeOutputPricingAuthority:value=>test.noAuthority?null:value,
    outputPriceAuthority:value=>value.pricing_authority,
    pricingAuthorityPrice:authority=>Number.isFinite(authority?.price)?authority.price:null,
    applyPricingAuthorityProjection:(value,authority)=>({...value,pricing_authority:authority,unit_price_override:authority.price}),
    recalculateOutputRow:value=>value,normalizeOutputRow:value=>value,
    preserveOutputRowIdentity:(_old,value)=>value,
    revokeOutputEditor:()=>{c.activeOutputEditor=null;},
    outputRowsToLineItems:(rows=state.outputRows)=>clone(rows),
    outputRowsValid:()=>({valid:true,errors:[]}),
    markOutputRowsDirty:()=>{state.outputRevision++;},
    // What the choice means for the last analysis is covered by tests/test_typed_prices_after_analysis.py.
    ListPriceChoices:{note:value=>chosen.push(value.source_basis_line_id),endWhereStaffPriced:()=>{}},
    syncControlStates:()=>{},renderPricingMatches:()=>{},renderMatchSummary:()=>{},
    renderOutputValidationMessages:value=>{if(value.length) messages.push(value);},
    queueQuoteSessionDraftStateSave:()=>calls.push('save'),resumeBlockedOutputDraftSave:()=>{},
    saveSessionState:()=>{}, refusedQuoteSave:{hold(){}},
    // Which saves are this page's own (#209) is covered by tests/test_quote_page_saves.py and tests/test_leaving_the_page_browser.py.
    ownQuoteSaves:{ page: "page-1", send: () => ({ headers: {} }), answered() {}, accepted() {}, copyWritten() {}, restore() {}, coversRestoredCopy() {}, forget() {}, unanswered: () => null },
    quoteSessionDraftComparisonKey:JSON.stringify,
    rememberConfirmedQuoteSessionDraft:(id,key)=>checkpoints.push({id,key}),
    // The tab's recovery acknowledgement (#209) is covered by the rendered tab test.
    setRecoveryAcknowledgedDraft:()=>{},recoveryDraftFingerprint:()=>'',draftFileContents:{listIsOwed:()=>false},
    quoteSessionSaveFailureFrom:()=>({}),
    PRICING_SELECTION_STALE_MESSAGE:'Synthetic stale selection',QUOTE_GONE_MESSAGE:'Synthetic quote gone',
    genericFailureMessage:()=> 'Synthetic safe failure',
    // Codes on messages have their own test (tests/test_error_codes.py); here a message is only its words.
    FAILURE_CODE_MESSAGES:new Map(),serverQuoteCommercialReviewFromResponse:()=>null,withErrorCode:text=>text,errorCodeFrom:()=> 'INTERNAL_ERROR',
    quoteSessionDraftSynchronizationFailureMessage:()=> 'Synthetic save failure',
    ensureQuoteSession:async()=>{
      calls.push('synchronise');
      assert.equal(JSON.stringify({rows:state.outputRows,reset:state.originalOutputRows}),initial,'No local catalogue promotion before server acknowledgement');
      if(test.concurrentClick) assert.equal(await c.applyOutputReferencePricing(button),'unchanged');
      state.pricingLedgerRevisions['quote-selection']['selected-row']=7;
      state.pricingDraftVersion=test.missingBaseline?false:savedVersion;
      if(test.changeAt==='save') change();
      return test.saveFailure?'':'quote-selection';
    },
    buildLineItemNormalizePayload:()=>({...(clone(input.payload || {})),line_items:clone(state.lineItems),quote_session:{session_id:state.quoteSessionId,draft_state:{lineItems:clone(state.lineItems),outputRows:clone(state.outputRows),quoteBasisSections:clone(state.quoteBasisSections)}}}),
    postJson:async(url,payload)=>{
      calls.push({url,payload:clone(payload)});
      assert.equal(JSON.stringify({rows:state.outputRows,reset:state.originalOutputRows}),initial);
      if(test.changeAt==='request') change();
      if(test.throwRequest) throw Error('synthetic transport interruption');
      const selected = clone(payload.line_items.find(value=>value.source_basis_line_id===row.source_basis_line_id));
      selected.pricing_authority={...selected.pricing_authority,variant:'catalog',price:18,catalog_item_id:row.pricing_keyword};
      if(url==='/api/line-items/normalize') {
        if(!test.existingGrant) selected.pricing_authority={variant:'historical'};
        return {ok:!test.normalizeFailure,data:{status:'normalized',line_items:test.badNormalization?[]:[selected]}};
      }
      if(test.changeAt==='selection') change();
      if(test.lostAnswer) return {ok:false,status:0,data:{fetch_failed:true}};
      const data = clone(input.response || {status:'normalized',selections:[{source_basis_line_id:row.source_basis_line_id,status:'selected'}],line_items:[selected,{source_basis_line_id:'removed-row'}],quote_session:{session_id:'quote-selection',draft_version:selectedVersion,pricing_ledger:{revision:8,rows:{'selected-row':8}}}});
      if(test.refused) {
        data.selections[0]={source_basis_line_id:row.source_basis_line_id,status:'refused',reason:test.refused};
        data.line_items[0].pricing_authority={variant:'none'};
        data.quote_session.pricing_ledger.rows['selected-row']=7;
      }
      if(test.unchanged) {
        data.quote_session.draft_version=savedVersion;
        data.quote_session.pricing_ledger={revision:7,rows:{'selected-row':7}};
      }
      if(test.httpFailure===409) Object.assign(data,{status:'conflict',...(test.gone?{quote_gone:true}:{})});
      if(test.malformed==='session') data.quote_session.session_id='quote-other';
      if(test.malformed==='rows') data.line_items.push(clone(data.line_items[0]));
      if(test.malformed==='row-id') data.line_items[0].source_basis_line_id='different-row';
      if(test.malformed==='outcome') data.selections=[];
      if(test.malformed==='authority') data.line_items[0].pricing_authority.variant='historical';
      if(test.malformed==='missing-authority') delete data.line_items[0].pricing_authority;
      if(test.malformed==='wrong-item') data.line_items[0].pricing_authority.catalog_item_id='synthetic-other';
      if(test.malformed==='missing-price') delete data.line_items[0].pricing_authority.price;
      if(test.malformed==='version') delete data.quote_session.draft_version;
      if(test.malformed==='same-version-advanced') data.quote_session.draft_version=savedVersion;
      if(test.malformed==='same-version-other-row') {
        data.quote_session.draft_version=savedVersion;
        data.quote_session.pricing_ledger.rows={'selected-row':7,'other-row':8};
      }
      const malformedRevisions={'ledger-string':'invalid','ledger-negative':-1,'ledger-fraction':1.5,'ledger-boolean':true,'ledger-unsafe':Number.MAX_SAFE_INTEGER+1,'ledger-stale':6,'new-version-unchanged':7};
      if(Object.hasOwn(malformedRevisions,test.malformed)) data.quote_session.pricing_ledger.rows['selected-row']=malformedRevisions[test.malformed];
      if(test.malformed==='ledger-empty') data.quote_session.pricing_ledger.rows={};
      if(test.malformed==='ledger-other') data.quote_session.pricing_ledger.rows={'other-row':8};
      if(test.malformed==='ledger-global') delete data.quote_session.pricing_ledger.revision;
      return {ok:!test.httpFailure,status:test.httpFailure || 200,data};
    },
  };
  function change() {
    if(test.change==='scope') state.browserRecoveryScope='other-scope';
    if(test.change==='epoch') c.browserRecoveryEpoch++;
    if(test.change==='session') state.quoteSessionId='quote-other';
    if(test.change==='revision') state.outputRevision++;
    if(test.change==='row') state.outputRows[1]={...row};
    if(test.change==='basis') state.quoteBasisSections[0].lines[0].tag='Exclude';
    if(test.change==='reference') currentReference={...currentReference,digest:'replacement'};
    if(test.change==='commercials') state.quoteCommercialSnapshot.pricing_basis.id='replacement';
    if(test.change==='unload') state.isPageUnloading=true;
    if(test.change==='auth') state.isRecoveryScopeTransitioning=true;
  }
  if(test.noEditor) c.activeOutputEditor=null;
  if(test.detached) button.isConnected=false;
  if(test.disabled) button.disabled=true;
  if(test.duplicate) state.outputRows.push({...row});
  if(test.missingRowId) row.source_basis_line_id='';
  if(test.staleEditor) c.activeOutputEditor.revision=4;
  if(test.busy) state.outputReferenceSelection={current:()=>true};
  // Sort by is covered by tests/test_refused_press_browser.py.
  c.outputRowsShown=rows=>rows;
  vm.createContext(c);
  if(test.productionRetry) {
    const transport=c.postJson;let selectionSends=0;
    c.fetchPostJsonResponse=async(url,payload)=>{
      if(url==='/api/quote-sessions/pricing-selections'&&selectionSends++===0) {
        calls.push({url,payload:clone(payload)});
        return {ok:false,status:403,json:async()=>({status:'forbidden'})};
      }
      const result=await transport(url,payload);
      return {ok:result.ok,status:result.status || 200,json:async()=>result.data};
    };
    c.refreshSessionToken=async()=>{if(test.changeAt==='refresh')change();return true;};
    c.adoptServerQuoteCommercialReview=async()=>{};
    c.logClientEvent=()=>{};
    vm.runInContext(extract('jsonFromResponse')+'\n'+extract('postJson'),c);
  }
  vm.runInContext([
    'normalizeBasisTag', 'isCustomPricingBasisLine', 'basisLineIsUnsizedNote', 'basisLineWaitsForItsTick',
    'currentReinclusionRows', 'withoutReincludedSelection', 'retainExcludedBasisPricingRows',
    'validQuoteDraftVersion', 'validPricingLedgerReceipt', 'unchangedDraftLedgerMatches', 'pricingSelectionRefusalReason',
    'selectedCatalogueAuthorityMatches', 'pricingSelectionAcknowledgement', 'rememberPricingSelectionAcknowledgement', 'rememberSavedDraftAsAcknowledged',
    'requireQuoteDraftReopen', ...(source.includes('function settlePricingSelection(') ? ['settlePricingSelection', 'heldBecause'] : []),
    'outputIsOlder', 'changeOutputRow', 'outputRowPlaces', 'outputRowLabel', 'refuseOutputReferencePricing', 'referencePriceNotGiven', 'applyOutputReferencePricing',
  ].map(extract).join('\n'),c);
  const result=await c.applyOutputReferencePricing(button);
  const requests=calls.filter(value=>typeof value==='object'&&value.url==='/api/quote-sessions/pricing-selections');
  const refusal=refusals[Object.keys(refusals).find(key=>test[key])];
  const shouldSelect=!refusal&&!test.busy&&!test.detached&&!test.disabled&&!test.saveFailure&&!test.missingBaseline&&test.changeAt!=='save'&&test.changeAt!=='request'&&!test.existingGrant&&!test.normalizeFailure&&!test.badNormalization&&!test.throwRequest;
  assert.equal(requests.length,shouldSelect?(test.productionRetry&&!test.changeAt?2:1):0,'No stale conditional retry; one explicit selection, plus only a current CSRF retry');
  if(requests.length) {
    assert.equal(requests[0].url,'/api/quote-sessions/pricing-selections');
    assert.equal(requests[0].payload.expected_draft_version,savedVersion);
    assert.deepEqual(requests[0].payload.pricing_selections,[{source_basis_line_id:row.source_basis_line_id,catalog_item_id:row.pricing_keyword,expected_revision:7}]);
    assert.deepEqual(requests[0].payload.line_items.map(value=>value.source_basis_line_id),['manual-row',row.source_basis_line_id]);
    assert.equal(requests[0].payload.quote_session.draft_state.lineItems[1].pricing_authority.variant,'catalog');
  }
  const success=(shouldSelect||test.existingGrant)&&!test.changeAt&&!test.refused&&!test.httpFailure&&!test.lostAnswer&&!test.malformed&&!test.throwRequest;
  assert.equal(result,success?'committed':(refusal||test.detached||test.disabled||test.busy?'unchanged':'blocked'));
  assert.deepEqual(chosen,success?[row.source_basis_line_id]:[],'Only a list price the server gave is noted as chosen');
  if(refusal) assert.equal(JSON.stringify(messages),JSON.stringify([[refusal]]),'A row Use reference price cannot price says why');
  if(test.detached||test.disabled||test.busy) assert.equal(messages.length,0,'A click with no live row, or on a disabled control, adds nothing');
  assert.equal(state.outputRows[0],other,'Other Output rows retain their identity and manual prices');
  assert.deepEqual(state.originalOutputRows,[{source_basis_line_id:'removed-row'}]);
  if(success) {
    assert.equal(state.outputRows.length,2);
    assert.equal(state.outputRows[1].pricing_authority.variant,'catalog');
    assert.equal(state.pricingLedgerRevisions['quote-selection']['selected-row'],test.existingGrant?7:8);
    assert.equal(state.pricingDraftVersion,test.existingGrant?savedVersion:selectedVersion);
    if(test.existingGrant) assert.equal(checkpoints.length,0,'Read-only normalisation must not acknowledge a write');
  } else if(!test.changeAt) assert.equal(state.outputRows[1],row,'No adoption on refusal or failure');
  if(!success) assert(!calls.includes('save'),'A failed selection must not queue a promoted draft');
  if(test.malformed) assert.equal(state.pricingLedgerRevisions['quote-selection']['selected-row'],7,'Malformed acknowledgement must not replace the revision cache');
  // A 401 or 403 is an answer: nothing was saved, so the quote is still the one this page last saved.
  const answered=[401,403].includes(test.httpFailure);
  if(answered) assert.equal(state.pricingDraftVersion,savedVersion,'A refusal that saved nothing leaves the quote as it was');
  // No answer or a server failure: saved or not, the next save goes on from it (#209).
  const unknown=test.lostAnswer||test.httpFailure===500;
  if(unknown) assert.equal(state.pricingDraftVersion,savedVersion,'An answer that never came leaves the quote open at its version');
  // Only a change elsewhere (409) is one: an answer the page cannot read says so (#445).
  if(!test.changeAt && shouldSelect) assert.equal(state.quoteSaveUnanswered || '',test.malformed?'INTERNAL_ERROR':test.gone?'NOT_FOUND':'',"Why this page may not save: 'another tab' only when it was one");
  if(test.malformed || test.httpFailure===409) assert.equal(state.pricingDraftVersion,false,'A conflict or an answer the page cannot read requires a reopen');
  if(test.httpFailure===409) assert.equal(JSON.stringify(messages.at(-1)),JSON.stringify([test.gone?'Synthetic quote gone':'Synthetic stale selection']),'A deleted quote is never called changed (#209)');
  if(test.malformed || (test.httpFailure && !answered) || test.lostAnswer || test.changeAt==='selection' || test.changeAt==='refresh') {
    assert.equal(checkpoints.length,0,'Unusable acknowledgement must not cache a draft');
  }
  if(test.refused || (success && !test.existingGrant)) {
    assert.equal(state.pricingDraftVersion,test.unchanged?savedVersion:selectedVersion,'Only the proved draft version is adopted');
    assert.equal(checkpoints.length,1);
  }
  if(!test.busy) assert.equal(state.outputReferenceSelection,null);
  return {result,requests,messages};
}
(async()=>{
  const reference={items:[{id:'synthetic-panel'},{id:'synthetic-other'}]};
  const bindingCases=[{}, {alias:true}, {keyword:'synthetic-panel'}, {keyword:'missing',blocked:true},
    {missingId:true,blocked:true}, {tag:'Exclude',blocked:true}, {tag:'Custom',blocked:true},
    {tag:'Confirm',blocked:true}, {custom:true,blocked:true}, {duplicate:true,blocked:true},
    {missingLine:true,blocked:true}, {missingItem:true,blocked:true}];
  for(const test of bindingCases) {
    const row={source_basis_line_id:test.missingId?'':'row',pricing_keyword:test.keyword || ''};
    const line={id:test.alias?'alias':'row',...(test.alias?{source_line_item_id:'row'}:{}),tag:test.tag || 'Include',custom_pricing:Boolean(test.custom),pricing_keyword:test.missingItem?'missing':'synthetic-panel'};
    const c={state:{quoteBasisSections:[{lines:test.missingLine?[]:test.duplicate?[line,{...line}]:[line]}]},String,
      normalizeBasisTag:value=>value,currentPricingReference:()=>reference,
      pricingReferenceCatalogItem:(ref,id)=>ref.items.find(item=>item.id===id) || null};
    vm.createContext(c);vm.runInContext(extract('outputReferenceCatalogItem'),c);
    assert.equal(c.outputReferenceCatalogItem(row)?.id || null,test.blocked?null:'synthetic-panel',JSON.stringify(test));
  }
  // Output checks a row's price the way it shows it: a row the server left without a price ("???") needs one,
  // and a refused selection says why, whatever the quote's commercial state. A row from before price authority
  // keeps its catalogue price only where no authority exists to show.
  const priceRuleCases=[
    {owned:false,authority:{variant:'none'},error:'Row 1: Unit price is required.'},
    {owned:false,authority:{variant:'none'},issue:'ineligible',error:'Row 1: This item needs pricing review. Choose a reference or enter a price manually.'},
    {owned:true,authority:{variant:'none'},issue:'unit_review_required',error:'Row 1: The selected reference uses a different quantity unit. Review the unit and enter a price manually if needed.'},
    {owned:true,authority:{variant:'none'},issue:'unit_missing',error:"Row 1: The analysis gave this item's quantity no unit, so the reference price was not used. Check the quantity and unit, then enter a price manually."},
    {owned:false,authority:{variant:'catalog',price:33},error:null},
    {owned:true,authority:{variant:'catalog',price:33},error:null},
    {owned:false,error:null},
    {owned:true,error:'Row 1: Unit price is required.'},
  ];
  for(const test of priceRuleCases) {
    const row={source_basis_line_id:'rail',description:'m length synthetic wall rail',quantity:4,unit:'m length',price_mode:'Priced',pricing_keyword:'synthetic-wall-rail',catalog_unit_price:33,unit_price_override:'',...(test.authority?{pricing_authority:test.authority}:{})};
    const c={state:{outputRows:[row],pricingIssues:test.issue?[{source_basis_line_id:'rail',reason:test.issue}]:[],quoteCommercialLifecycle:test.owned?'EXISTING':'NEW_UNINITIALISED'},
      Object,Array,String,Number,Math,
      currentPricingReference:()=>({id:'synthetic-reference'}),pricingReferenceCatalogItem:()=>({id:'synthetic-wall-rail'}),outputRowsShown:rows=>rows,
      normalizeOutputPricingAuthority:value=>value,canonicalPricingAuthorityText:value=>String(value||'').trim(),
      PRICING_AUTHORITY_TRUSTED_VARIANTS:new Set(['manual','catalog','included']),roundCommercialCents:value=>Math.round(value*100)/100};
    vm.createContext(c);
    vm.runInContext(['quoteCommercialStateIsOwned','numberOrNull','pricingAuthorityNumber','pricingAuthorityPrice','effectiveOutputUnitPrice',
      'unitPriceEditKind','outputPricingIsDeferred','pricingSelectionReviewMessage','outputRowsValid'].map(extract).join('\n'),c);
    const result=c.outputRowsValid([row]);
    assert.equal(JSON.stringify(result),JSON.stringify(test.error?{valid:false,errors:[test.error]}:{valid:true,errors:[]}),JSON.stringify(test));
  }
  if(input.single) return console.log(JSON.stringify(await run(input.single)));
  const cases=['catalog','manual','included','historical','none'].map(variant=>({variant}));
  cases.push({concurrentClick:true},{existingGrant:true},{normalizeFailure:true},{badNormalization:true},{detached:true},{disabled:true},{busy:true},...Object.keys(refusals).map(key=>({[key]:true})),{saveFailure:true},{throwRequest:true},{missingBaseline:true});
  for(const httpFailure of [401,403,409,500]) cases.push({httpFailure});
  cases.push({httpFailure:409,gone:true},{lostAnswer:true});
  for(const refused of ['unit_review_required','contradiction','not_in_catalogue','reference_changed','ineligible']) cases.push({refused});
  cases.push({unchanged:true,malformed:'same-version-unchanged'},{unchanged:true,refused:'ineligible'});
  for(const malformed of ['session','rows','row-id','outcome','authority','missing-authority','wrong-item','missing-price','version','ledger-empty','ledger-string','ledger-other','ledger-negative','ledger-fraction','ledger-boolean','ledger-unsafe','ledger-stale','ledger-global','same-version-advanced','same-version-other-row','new-version-unchanged']) cases.push({malformed});
  for(const changeAt of ['save','request','selection']) for(const change of ['scope','epoch','session','revision','row','basis','reference','commercials','unload','auth']) cases.push({changeAt,change});
  cases.push({productionRetry:true});
  for(const change of ['scope','epoch','session','revision','row','basis','reference','commercials','unload','auth']) cases.push({productionRetry:true,changeAt:'refresh',change});
  for(const test of cases) {try {await run(test);} catch(error) {error.message=JSON.stringify(test)+': '+error.message;throw error;}}
  console.log(JSON.stringify({status:'PASS',cases:cases.length,bindingCases:bindingCases.length,priceRuleCases:priceRuleCases.length}));
})().catch(error=>{console.error(error);process.exitCode=1;});
