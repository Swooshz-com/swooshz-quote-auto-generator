// Production startup, with bounded synthetic prerequisite/persistence adapters.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync('webapp/static/app.js', 'utf8');
const boot = source.slice(source.lastIndexOf('async function boot() {'), source.lastIndexOf('\nboot();'));
const snapshotParser = source.slice(source.indexOf('function quoteSessionSnapshotForRestoration('), source.indexOf('async function applyQuoteSessionSnapshot('));
const readiness = snapshotParser + source.slice(source.indexOf('function startupPricingReferenceIsAvailable() {'), source.lastIndexOf('async function boot() {'));
function extract(name, text = source) {
  let start = text.indexOf('function ' + name + '(');
  assert.ok(start >= 0, name);
  if (text.slice(start - 6, start) === 'async ') start -= 6;
  const body = text.indexOf(') {', start) + 2;
  let depth = 0;
  for (let i = body; i < text.length; i++) {
    if (text[i] === '{') depth++;
    if (text[i] === '}' && --depth === 0) return text.slice(start, i + 1);
  }
  throw Error('Unclosed ' + name);
}

assert.ok(boot.startsWith('async function boot() {'));
// What the page's reader gives for a body cut short or not JSON.
const jsonFromResponse = (response) => response.json().catch(() => ({ status: 'failed', response_parse_failed: true }));
const startupReads = source.match(/\nclass StartupReads \{[^]*?\n\}\n/)[0];
const filesGoneReason = source.match(/^const REFERENCE_FILES_GONE_REASON = .*;$/m)[0];

// kept: what the page restored that changes which question goes out early, or whether the early list still counts.
async function check(mode, kept = {}) {
  const calls = [];
  // The tab's record of a running action, which the page's own copyKeptForSignIn reads.
  let action = kept.operation ? JSON.stringify(kept.operation) : null;
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const c = {
    state: { isBooting: true, activeAppView: kept.view || 'quote', activeJob: null, signInId: 'now', images: kept.images || [], quoteSessionDraftSaveStarted: kept.saved === true, quoteViewOnly: kept.viewOnly === true },
    jsonFromResponse,
    fetchAnswer: async (url) => { calls.push(['ask-early', url]); return { status: 200, json: async () => ({ browser_recovery_scope: 'current', early: url }) }; },
    getJson: async (url) => { calls.push(['ask', url]); return { ok: true, status: 200, data: {} }; },
    safeWorkspaceViewJson: () => (kept.view ? { activeAppView: kept.view } : null),
    ownQuoteSaves: { unanswered: () => kept.unanswered || null },
    safeSessionJson: () => null,
    isPlainObject: value => value && typeof value === 'object' && !Array.isArray(value),
    QUOTE_SESSION_STATE_VERSION: 1,
    currentBrowserRecoveryScope: () => 'current',
    setDashboardLoadingState: (busy, text) => calls.push(['loading', busy, text]),
    wireEvents() {}, clearLegacyLocalCompanyPresets() {},
    // This tab's own recovery id comes first; a restored quote is then checked against the server's copy (#209).
    browserTabRecovery: {
      start: async () => { calls.push(['tab-id']); return { duplicate: false, takenFrom: kept.takenFrom || '' }; },
      otherTabCopies: () => [], letGoOfClosed() {},
      announceSignIn() {},
      adoptLegacyRecords: () => false, removeIdleTabRecords: () => [],
      holdsOtherScope: (scope) => { calls.push(['scope-check', scope]); return false; },
    },
    sessionFileScopes: { holdsOtherScope: async () => false },
    settleEarlierSessionFiles: async (scope) => { calls.push(['earlier-files', scope]); return { otherScope: false, files: Promise.resolve(['earlier-file']) }; },
    draftFileContents: { load: async (files) => calls.push(['load-earlier-files', ...files]), serverLacks: () => kept.serverLacks === true },
    clearStoredWork: async () => calls.push(['purge']),
    clearSessionFiles: async () => {}, takeSessionFilesOf: async () => {},
    reconcileRestoredQuoteWithServer: async () => calls.push(['reconcile']),
    initializeSession: async () => mode !== 'session-failed',
    // The What's new list loads once sign-in is ready (#198).
    whatsNewPanel: { load: async () => calls.push(['whats-new']) },
    restoredWorkspaceViewState: () => (kept.view ? { activeAppView: kept.view, signInId: kept.newSignIn ? 'before' : 'now' } : null),
    clearDashboardOperation() { action = null; }, saveWorkspaceViewState() {}, overlayKeptForSignIn: () => '',
    keptQuoteIsSettled: () => kept.settled === true, pickedReferenceGoneIsSaid: () => false, keptQuoteIsOnDashboard: () => kept.onDashboard !== false,
    untakenPricingReference: () => kept.picked || null,
    returnToDashboard: async () => calls.push(['return-to-dashboard']),
    authenticationRecoveryMarkerPresent: () => false,
    restoredDashboardOperation: () => JSON.parse(action),
    DASHBOARD_OPERATION_STORAGE_KEY: 'operation', tabRecordKey: (key) => key, window: { localStorage: { getItem: () => action } },
    dashboardOperationLoadingOptions: () => ({}),
    loadProfiles: async (read) => {
      calls.push(['profiles', (await read('/api/profiles')).data.early || '']);
      if (mode === 'throw') throw new Error('synthetic prerequisite failure');
      if (mode === 'pending') return pending;
      return mode === 'ready';
    },
    setInitialValues: async () => { calls.push(['restore']); c.state.activeJob = kept.job || null; return true; },
    dropSettledIdleCopies: async () => {}, refusedQuoteSave: { own: () => ({ unsent: null }) }, sayEntryNotKept() {}, sayFilesNotCopied() {}, halfTypedReMessage: { sayIfNotPutBack() {}, openAgain() {} },
    applyWorkspaceViewState() {}, showQuoteFlow: () => calls.push(['quote']),
    showDashboard: () => calls.push(['dashboard']), checkHealth() {},
    syncControlStates: () => calls.push(['persist']),
    finishAuthenticationRecovery: () => calls.push(['auth-finish']),
    resumeSavedJob: async () => calls.push(['resume-job']),
    // An action that could not go on leaves staff on the Dashboard.
    resumeDashboardOperation: async () => { calls.push(['resume-dashboard']); return false; },
    loadQuoteDashboard: async ({ read, preserveViewState }) => { calls.push(['load-view', preserveViewState], ['load-dashboard', read ? (await read('/api/quote-sessions')).data.early || '' : 'asked now']); },
    restoreRestorableOverlay: () => calls.push(['overlay']),
    withErrorCode: (text) => text,
    showOlderRecoveryCopyHoldNotice: () => calls.push(['older-copy-notice']),
    newQuoteCopyHasWork: () => false,
    renderMessages: (messages, tone, { source }) => calls.push(['said', source, tone, ...messages]),
    stepMessagePopup: { isOpen: () => kept.popupOpen === true }, saySavedQuoteDiffers: () => calls.push(['reference-tax-notice']),
    // A restored quote this page cannot save says so once at the end of boot (#209).
    quoteSaveConflict: { held: () => false, report: (options) => { calls.push(['held-notice', options?.once === true]); return false; },
      noteSize() {} },
  };
  vm.createContext(c);
  vm.runInContext(startupReads + readiness + extract('workspaceViewIsFromEarlierSignIn') + extract('basisChatReplyWaits') + extract('copyKeptForSignIn')
    + filesGoneReason + extract('referenceFileHasPayload') + extract('isHeldDesign') + extract('referenceFileIsHere') + extract('filesGoneFromQuote') + extract('sayFilesGone') + extract('sayNewQuoteWasLeft') + boot, c);
  const result = c.boot();
  if (mode === 'pending') {
    await new Promise(setImmediate);
    assert.ok(c.state.isBooting, 'pending prerequisite released the write fence');
    assert.deepStrictEqual(calls.filter(x => ['restore','persist','resume-job','resume-dashboard'].includes(x[0])), []);
    release(false);
  }
  await result;
  if (Object.keys(kept).length) return calls;
  if (mode === 'ready') {
    assert.strictEqual(c.state.isBooting, false);
    for (const event of ['tab-id','whats-new','restore','reconcile','persist','resume-job','auth-finish','overlay','reference-tax-notice','older-copy-notice','held-notice']) {
      assert.strictEqual(calls.filter(x => x[0] === event).length, 1, event);
    }
    assert.deepStrictEqual(calls.find(x => x[0] === 'held-notice'), ['held-notice', true], 'boot did not say a held quote once');
    const order = ['tab-id', 'scope-check', 'earlier-files', 'profiles', 'restore', 'reconcile', 'persist'].map(event => calls.findIndex(x => x[0] === event));
    assert.deepStrictEqual([...order].sort((a, b) => a - b), order, 'tab id, sign-in check, earlier build files, restore, server check and first write out of order');
    assert.deepStrictEqual(calls.find(x => x[0] === 'scope-check'), ['scope-check', 'current'], 'other sign-ins not checked against this one');
    assert.strictEqual(calls.filter(x => x[0] === 'purge').length, 0, 'purged with no other sign-in stored');
    assert.deepStrictEqual(calls.filter(x => x[0] === 'load-earlier-files'), [['load-earlier-files', 'earlier-file']], 'late earlier build files not offered to the open page');
    assert.ok(calls.findIndex(x => x[0] === 'load-earlier-files') > calls.findIndex(x => x[0] === 'reconcile'), 'earlier build files loaded before the quote was restored');
    assert.deepStrictEqual(calls.filter(x => x[0] === 'earlier-files'), [['earlier-files', 'current']], 'earlier build files not settled once for this sign-in');
    assert.ok(calls.findIndex(x => x[0] === 'held-notice') > calls.findIndex(x => x[0] === 'older-copy-notice'), 'held notice before the older-copy notice');
  } else {
    assert.deepStrictEqual(calls.filter(x => ['restore','reconcile','persist','resume-job','resume-dashboard','auth-finish','overlay'].includes(x[0])), [], mode);
    if (mode === 'session-failed') {
      assert.deepStrictEqual(calls.filter(x => x[0] === 'whats-new'), [], 'What\'s new loaded without a ready sign-in');
    } else {
      assert.ok(c.state.isBooting, 'failed prerequisite released the write fence');
      assert.ok(calls.some(x => x[0] === 'loading' && x[2]?.title === 'Workspace unavailable'));
    }
  }
}
// The list asked for with the session (#429) counts on the Dashboard, unless a job or an unfinished action goes on or a save
// of the page just left has no answer: each may change it after it was read. A refresh on a quote asks for no list.
async function checkEarlyList() {
  const early = '/api/quote-sessions';
  const cases = [
    [{ view: 'dashboard' }, [early], early],
    [{ view: 'dashboard', job: { type: 'generate' } }, [early], 'asked now'],
    [{ view: 'dashboard', operation: { type: 'duplicate' } }, [early], 'asked now'],
    // After a new sign-in a copy goes on, and a quote that was being opened does not (#445).
    [{ view: 'dashboard', newSignIn: true, operation: { type: 'duplicate' } }, [early], 'asked now'],
    [{ view: 'dashboard', newSignIn: true, operation: { type: 'modify' } }, [early], early],
    [{ view: 'dashboard', unanswered: { change: false } }, [early], 'asked now'],
    [{ view: 'quote' }, [], undefined],
  ];
  for (const [kept, asked, used] of cases) {
    const calls = await check('ready', kept);
    assert.deepStrictEqual(calls.filter(x => x[0] === 'ask-early').map(x => x[1]), ['/api/profiles', ...asked], JSON.stringify(kept));
    assert.deepStrictEqual(calls.filter(x => x[0] === 'profiles').map(x => x[1]), ['/api/profiles'], JSON.stringify(kept));
    assert.strictEqual(calls.find(x => x[0] === 'load-dashboard')?.[1], used, JSON.stringify(kept));
    const order = ['tab-id', 'ask-early', 'scope-check', 'profiles'].map(event => calls.findIndex(x => x[0] === event));
    assert.deepStrictEqual([...order].sort((a, b) => a - b), order, 'an early answer was used before the other sign-ins were checked');
  }
  return cases.length;
}

// The kept quote is compared with the server's before anything shows, unless all of it is saved and the page goes to the
// Dashboard, also from a quote left open before a new sign-in (#429).
async function checkKeptQuote() {
  const cases = [
    [{ view: 'dashboard', settled: true }, ['load-view true']],
    [{ view: 'dashboard' }, ['reconcile', 'load-view true']],
    [{ view: 'quote', settled: true }, ['reconcile']],
    [{ view: 'quote', settled: true, newSignIn: true }, ['load-view false']],
    [{ view: 'quote', newSignIn: true }, ['reconcile', 'return-to-dashboard']],
    [{ view: 'quote', newSignIn: true, picked: { id: 'another' } }, ['reconcile']],
    [{ view: 'quote', settled: true, newSignIn: true, onDashboard: false }, ['reconcile']],
  ];
  for (const [kept, expected] of cases) {
    const calls = await check('ready', kept);
    assert.deepStrictEqual(calls.filter(x => ['reconcile', 'return-to-dashboard', 'load-view'].includes(x[0])).map(x => x.join(' ')), expected, JSON.stringify(kept));
  }
  // Each thing that waits, or may be missing on the server, keeps it from being settled.
  const settled = (change = {}) => {
    const c = vm.createContext({ state: { pricingDraftVersion: 'v1', basisChat: {}, activeJob: null }, validQuoteDraftVersion: (value) => value === 'v1',
      recoveryCleanDraftVersion: () => 'v1', ownQuoteSaves: { unanswered: () => null }, quoteSaveConflict: { held: () => false }, entryNotKept: null,
      halfTypedReMessage: { now: () => null }, basisChatReplyWaits: () => false, draftFileContents: { listIsOwed: () => false }, untakenPricingReference: () => null,
      filesWaiting: { here: () => [] }, ...change });
    return vm.runInContext(extract('keptQuoteIsSettled') + ';keptQuoteIsSettled()', c);
  };
  const waits = [{ state: { pricingDraftVersion: 'create' } }, { state: { pricingDraftVersion: false } }, { recoveryCleanDraftVersion: () => '' },
    { ownQuoteSaves: { unanswered: () => ({ change: false }) } }, { quoteSaveConflict: { held: () => true } }, { entryNotKept: { text: '7' } },
    { halfTypedReMessage: { now: () => ({ text: 'Re' }) } }, { basisChatReplyWaits: () => true }, { draftFileContents: { listIsOwed: () => true } },
    { untakenPricingReference: () => ({ id: 'another' }) }, { filesWaiting: { here: () => [{ name: 'stand.pdf', lost: true }] } }];
  assert.strictEqual(settled(), true);
  waits.forEach((change, index) => assert.strictEqual(settled(change), false, 'waiting work ' + index));
  return cases.length + waits.length;
}

// A quote that comes back without a file it names says so once, after what tells of more work to lose: one never saved, and
// a saved one once the server said that it lacks the file too, unless staff may only read it (#390).
async function checkFilesGone() {
  const gone = JSON.parse(filesGoneReason.match(/= (".*");$/)[1]);
  const left = 'This new quote was left in another tab. To start an empty one, press Dashboard, then New Quote.';
  const without = { name: 'booth.png' }, whole = { name: 'booth.png', data_url: 'data:image/png;base64,AA==' };
  const cases = [
    [{ images: [without] }, [[gone]]],
    [{ images: [whole, without] }, [[gone]]],
    [{ images: [whole] }, []],
    [{ images: [without], saved: true }, []],
    [{ images: [without], saved: true, serverLacks: true }, [[gone]]],
    [{ images: [without], saved: true, serverLacks: true, takenFrom: 'closed-tab' }, [[gone]]],
    [{ images: [without], saved: true, serverLacks: true, viewOnly: true }, []],
    [{ images: [without], saved: true, serverLacks: true, popupOpen: true }, []],
    [{ images: [whole], saved: true, serverLacks: true }, []],
    [{ images: [without], popupOpen: true }, []],
    [{ images: [without], takenFrom: 'closed-tab' }, [[left, gone]]],
    [{ images: [whole], takenFrom: 'closed-tab' }, [[left]]],
  ];
  for (const [kept, expected] of cases) {
    const calls = await check('ready', { view: 'quote', ...kept });
    assert.deepStrictEqual(calls.filter(x => x[0] === 'said'), expected.map(lines => ['said', 'left_new_quote', 'warn', ...lines]), JSON.stringify(kept));
  }
  return cases.length;
}

// An early answer counts once, only for the person signed in, only whole and only for a few seconds; else it is asked again.
async function checkEarlyAnswers() {
  const own = { status: 200, json: async () => ({ browser_recovery_scope: 'me', list: 1 }) };
  const cases = [
    ['own', own, 0, true], ['at the limit', own, 5000, true], ['too old', own, 5001, false], ['a clock set back', own, -1, false],
    ['of another person', { status: 200, json: async () => ({ browser_recovery_scope: 'other' }) }, 0, false],
    ['that names nobody', { status: 200, json: async () => ({}) }, 0, false],
    ['nobody signed in', { status: 200, json: async () => ({ browser_recovery_scope: '' }) }, 0, false, ''],
    ['refused', { status: 401, json: async () => ({ status: 'auth_required', browser_recovery_scope: 'me' }) }, 0, false],
    ['cut short', { status: 200, json: async () => { throw new SyntaxError('cut'); } }, 0, false],
    ['no data', { status: 200, json: async () => null }, 0, false],
    ['lost', null, 0, false],
  ];
  for (const [name, response, age, counts, scope = 'me'] of cases) {
    let now = 1000000;
    const again = [];
    const c = vm.createContext({ jsonFromResponse });
    vm.runInContext(startupReads + ';this.StartupReads = StartupReads;', c);
    const reads = new c.StartupReads({ now: () => now, scope: () => scope,
      ask: async () => { if (!response) throw new TypeError('lost'); return response; },
      askAgain: async (...asked) => { again.push(asked); return 'asked again'; } });
    reads.start('/list');
    await new Promise(setImmediate);
    now += age;
    const first = await reads.answer('/list', { log: false });
    if (counts) assert.deepStrictEqual([first.ok, first.status, first.data.list, again.length], [true, 200, 1, 0], name);
    else assert.deepStrictEqual([first, again], ['asked again', [['/list', { log: false }]]], name);
    assert.strictEqual(await reads.answer('/list'), 'asked again', name + ': used twice');
  }
  return cases.length;
}

// Run the maintained driver's actual baseline prefix with the production save
// owner and explicitly released acknowledgements, without browser timing.
async function checkSaveCompletionBoundary() {
  const driver = fs.readFileSync('scripts/playwright-owner-uat-basis-repair.mjs', 'utf8');
  const loop = '      for (const fault of profileRecoveryFaults) {';
  const begin = driver.indexOf(loop) + loop.length;
  const end = driver.indexOf('        const metadataBeforeOutage =', begin);
  assert.ok(begin >= loop.length && end > begin);
  const boundary = driver.slice(begin, end);
  const completion = /^        await finishPendingQuoteSaves\(page, targetId\);\r?\n/m;
  assert.strictEqual(boundary.split(completion).length, 2);
  const priorBoundary = boundary.replace(completion, '');
  const helper = extract('finishPendingQuoteSaves', driver);
  const owner = ['clearQuoteSessionDraftSaveTimer', 'ensureQuoteSession', 'quoteHasRows', 'takeChangedPricingReference', 'openBoxHoldsSave', 'saveQuoteSessionDraftState'].map(name => extract(name)).join('\n');
  let cases = 0;
  const turn = () => new Promise(setImmediate);
  async function run(mode, corrected = true) {
    const storage = new Map(), requests = [], pending = [];
    let revision = 0, confirmed = mode === 'timer-confirmed', captured = null, cleared = 0;
    const c = {
      state: { quoteSessionId: 'synthetic-session', authenticated: true, isBooting: false,
        isSigningOut: false, authenticationRecoveryRequested: false, isRecoveryScopeTransitioning: false,
        basisConfirmed: true, lineItems: [], outputRows: [], quoteBasisSections: [], quoteCommercialReview: null },
      targetId: 'synthetic-session', scope: 'synthetic-scope', fault: 'unavailable',
      QUOTE_SESSION_STORAGE_KEY: 'quote', WORKSPACE_VIEW_STORAGE_KEY: 'workspace', tabRecordKey: name => name,
      performance: { now: () => 0 },
      // The page is left as soon as the driver listens for that: what is kept then is the baseline.
      window: { clearTimeout: () => { cleared++; }, addEventListener: (_type, left) => left() },
      sessionStorage: { setItem: (_name, text) => { captured = JSON.parse(text); } },
      localStorage: { getItem: key => storage.get(key) || null },
      currentBrowserRecoveryScope: () => c.scope,
      commitActiveOutputEditor: () => null, quoteSessionDraftStateCanSave: () => true,
      currentQuoteSessionDraftState: () => ({ rows: ['synthetic-row'] }), sessionFileRecordsFromDraft: () => [],
      quoteSessionDraftComparisonKey: () => 'draft', refusedQuoteSave: { say() {} },
      ownQuoteSaves: { page: "page-1", send: () => ({ headers: {} }), answered() {}, accepted() {}, copyWritten() {}, restore() {}, coversRestoredCopy() {}, forget() {}, unanswered: () => null, changeIsUnheard: () => false },
      draftFileContents: { holdsBackList: () => false, listIsConfirmed: () => confirmed },
      safeQuoteSessionId: value => value || '', ensureClientQuoteSessionId: () => c.state.quoteSessionId,
      quoteSessionDraftIsConfirmed: () => confirmed,
      saveSessionState: () => {
        storage.set('quote', JSON.stringify({ savedAt: ++revision, rows: ['synthetic-row'] }));
        storage.set('workspace', JSON.stringify({ savedAt: revision, menu: 'output' }));
      },
      saveCurrentQuoteSession: () => {
        requests.push(true);
        return new Promise(resolve => pending.push(success => {
          confirmed = success;
          resolve(success ? { session_id: c.state.quoteSessionId } : null);
        }));
      },
    };
    c.saveSessionState();
    c.page = { evaluate: async (callback, argument) => callback(argument) };
    vm.createContext(c);
    vm.runInContext('let quoteSessionDraftSaveTimer = null, quoteSessionDraftSavePromise = null;\n' + owner + '\n' + helper, c);
    const saves = [];
    if (['pending', 'queued', 'failed', 'scope-changed'].includes(mode)) {
      saves.push(vm.runInContext('saveQuoteSessionDraftState({quoteGenerated:true})', c));
      if (mode === 'queued') saves.push(vm.runInContext('saveQuoteSessionDraftState({quoteGenerated:true})', c));
    }
    if (mode.startsWith('timer-')) vm.runInContext('quoteSessionDraftSaveTimer = { kind: "timer", id: 7, options: {} };', c);
    if (mode === 'wrong-target') c.state.quoteSessionId = 'different-session';
    const completionResult = vm.runInContext('(async () => {' + (corrected ? boundary : priorBoundary) + '\n })()', c)
      .then(value => ({ value }), error => ({ error }));
    await turn();
    const beforeRelease = captured !== null;
    if (['pending', 'queued', 'failed', 'scope-changed', 'timer-pending'].includes(mode)) {
      assert.strictEqual(pending.length, 1, mode + ': controlled acknowledgement not pending');
      if (mode === 'scope-changed') c.scope = 'changed-synthetic-scope';
      pending.shift()(mode !== 'failed');
    }
    const outcome = await completionResult;
    await Promise.all(saves);
    if (['failed', 'scope-changed', 'wrong-target'].includes(mode)) {
      assert.ok(outcome.error, mode + ': invalid completion admitted a baseline');
      assert.strictEqual(captured, null, mode + ': captured a baseline after failure/context change');
    } else {
      assert.ok(!outcome.error, mode);
      assert.ok(captured, mode + ': baseline missing');
      const unchanged = captured.quote === storage.get('quote') && captured.workspace === storage.get('workspace');
      assert.strictEqual(unchanged, corrected, mode + ': save completion/baseline ordering');
      if (mode === 'pending' || mode === 'queued' || mode === 'timer-pending') assert.strictEqual(beforeRelease, !corrected, mode + ': baseline did not wait for owner');
      assert.strictEqual(vm.runInContext('quoteSessionDraftSavePromise === null && quoteSessionDraftSaveTimer === null', c), true);
      if (mode.startsWith('timer-')) assert.strictEqual(cleared, 1, mode);
      if (mode === 'settled' || mode === 'timer-confirmed') assert.strictEqual(requests.length, 0, mode + ': unnecessary save');
    }
    cases++;
  }
  await run('pending', false); // Former prefix observes the old owner's savedAt rewrite after baseline.
  for (const mode of ['settled', 'pending', 'timer-pending', 'timer-confirmed', 'queued', 'failed', 'scope-changed', 'wrong-target']) await run(mode);
  return cases;
}

(async () => {
  for (const mode of ['session-failed','false','throw','pending','ready']) await check(mode);
  const reference = {id:'reference-a',source:'local',currency:'SGD',digest_sha256:'sha256:'+'a'.repeat(64)};
  const saved = {version:1,browserRecoveryScope:'current',pricingReferenceId:'reference-a',pricingReferenceSource:'local',outputRows:[{source_basis_line_id:'row-a'}]};
  // The fourth value is what the server says it left out of the list as unreadable (null: an answer without it). A quote
  // whose reference is gone opens with its pricing review; one whose reference is only unreadable now is held (#250).
  const leftOut = {id:'reference-a',source:'local'};
  const cases = [
    [saved, [reference], true], [saved, [], true],
    [saved, [{}], true], [saved, [null], true],
    [saved, [{...reference,id:'other'}], true],
    [saved, [{...reference,source:'company'}], true],
    [saved, [reference,reference], false],
    [{...saved,pricingReferenceId:''}, [reference], true],
    [saved, [], false, [leftOut]], [saved, [], false, null], [saved, [], false, undefined],
    [saved, [{...reference,id:'other'}], true, [{...leftOut,id:'other-damaged'}, {...leftOut,source:'company'}]],
    [saved, [reference], true, [{...leftOut,id:'other-damaged'}]],
    [{...saved,quote_session:'broken'}, [], false],
    [{...saved,browserRecoveryScope:'other'}, [], true],
    [{...saved,version:2}, [], true],
    [{...saved,outputRows:[]}, [], true], [null, [], true],
    [{...saved,outputRows:[],originalOutputRows:[{}]}, [], true],
  ];
  for (const [snapshot,references,expected,...unavailable] of cases) {
    const c = {state:{pricingReferences:references,unavailablePricingReferences:unavailable.length ? unavailable[0] : []},safeSessionJson:()=>snapshot,QUOTE_SESSION_STATE_VERSION:1,currentBrowserRecoveryScope:()=> 'current',
      isPlainObject:v=>v && typeof v==='object' && !Array.isArray(v),
      pricingReferenceAuthorityBasis:r=>r && r.id && r.source && r.currency && r.digest_sha256 ? r : null};
    const before=JSON.stringify({snapshot,references});vm.createContext(c);vm.runInContext(readiness,c);
    assert.strictEqual(c.startupPricingReferenceIsAvailable(),expected,before + JSON.stringify(unavailable));
    assert.strictEqual(JSON.stringify({snapshot,references}),before);
  }
  const authorityCode = source.slice(source.indexOf('const PRICING_REFERENCE_SOURCES ='), source.indexOf('const QUOTE_COMMERCIAL_REVIEW_SCHEMA ='))
    + ['canonicalPricingAuthorityText','pricingAuthorityWords','canonicalPricingAuthorityUnit','pricingAuthorityVersionIsValid',
      'pricingAuthorityContext','pricingAuthorityContextMatches','pricingAuthorityNumber','pricingReferenceAuthorityBasis',
      'pricingReferenceCatalogItem','pricingAuthorityCatalogDescription','normalizePricingAuthority',
      'pricingAuthorityPresentationRow','normalizeOutputPricingAuthority','bracketedCatalogReferenceParts',
      'quoteCommercialStrictDataEqual','isPlainObject'].map(name => extract(name)).join('\n')
    + source.match(/\nclass PricingReferenceMemory \{[^]*?\n\}\n/)[0];
  const item = {id:'synthetic-item',section:'Synthetic',description:'Synthetic panel',unit_hint:'sqm',sale_unit_price:9.5};
  const catalogReference = {...reference,authority_items:[item]};
  const row = {source_basis_line_id:'row-a',section:item.section,description:item.description,unit:'sqm',pricing_keyword:item.id};
  row.pricing_authority = {schema:'swooshz.pricing-authority.v1',version:1,variant:'catalog',context:{...row},currency:'SGD',price:9.5,
    catalog_item_id:item.id,catalog_source:reference.source,catalog_digest:reference.digest_sha256,
    catalog_section:item.section,catalog_description:item.description,catalog_unit:'sqm'};
  const contentCases = [];
  const faults = [[],[null],[{...item,id:'missing'}],[item,item],
    [{...item,sale_unit_price:'invalid'}],[{...item,sale_unit_price:-1}],
    [{...item,sale_unit_price:10.5}],[{...item,unit_hint:'lot'}],
    [{...item,description:'Different synthetic panel'}],[{...item,section:'Other synthetic section'}]];
  for (const field of ['lineItems','outputRows','originalOutputRows']) {
    const snapshot = {...saved,outputRows:[],[field]:[row]};
    contentCases.push([snapshot,[catalogReference],true]);
    for (const items of faults) contentCases.push([snapshot,[{...catalogReference,authority_items:items}],false]);
    for (const value of [null,{},'invalid']) contentCases.push([snapshot,[{...catalogReference,authority_items:value}],false]);
  }
  const priced = {...saved,outputRows:[row]};
  contentCases.push(
    [priced,[{...catalogReference,authority_items:undefined,items:[item]}],true],
    [priced,[{...catalogReference,authority_items:[null,item]}],true],
    [priced,[{...catalogReference,digest_sha256:'sha256:'+'b'.repeat(64),authority_items:[]}],true],
    [priced,[{...catalogReference,currency:'USD',authority_items:[]}],true],
    [{...saved,outputRows:[{...row,pricing_authority:{variant:'manual'}}]},[{...catalogReference,authority_items:[]}],true],
    [{version:1,browserRecoveryScope:'current',draft_state:{pricingReferenceId:reference.id,pricingReferenceSource:reference.source,outputRows:[row]}},[catalogReference],true],
    [{version:1,browserRecoveryScope:'current',quote_session:{draft_state:{pricingReferenceId:reference.id,pricingReferenceSource:reference.source,outputRows:[row]}}},[{...catalogReference,authority_items:[]}],false]
  );
  for (const [snapshot,references,expected] of contentCases) {
    const c = {state:{pricingReferences:references},safeSessionJson:()=>snapshot,QUOTE_SESSION_STATE_VERSION:1,currentBrowserRecoveryScope:()=> 'current',
      roundCommercialCents:value=>Math.round(value*100)/100,
      snapshotText:JSON.stringify(snapshot),referenceText:JSON.stringify(references)};
    const before=JSON.stringify({snapshot,references});vm.createContext(c);vm.runInContext(authorityCode+readiness,c);
    // Production plain-object checks must see objects from the same VM realm.
    vm.runInContext('const snapshot = JSON.parse(snapshotText); state.pricingReferences = JSON.parse(referenceText); safeSessionJson = () => snapshot;',c);
    assert.strictEqual(c.startupPricingReferenceIsAvailable(),expected,JSON.stringify({snapshot,references}));
    assert.strictEqual(vm.runInContext('JSON.stringify({snapshot,references:state.pricingReferences})',c),before);
    assert.strictEqual(JSON.stringify({snapshot,references}),before);
  }
  const completionCases = await checkSaveCompletionBoundary();
  const earlyCases = await checkEarlyList() + await checkEarlyAnswers();
  const keptCases = await checkKeptQuote();
  const filesGoneCases = await checkFilesGone();
  process.stdout.write(JSON.stringify({status:'PASS', cases:5, referenceCases:cases.length, contentCases:contentCases.length, completionCases, earlyCases, keptCases, filesGoneCases, baseCompletionRed:true, headCompletionGreen:true})+'\n');
})().catch(e => { console.error(e); process.exitCode=1; });
