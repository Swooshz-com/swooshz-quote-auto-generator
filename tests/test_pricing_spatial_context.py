"""Independent primary-object wording survives spatial catalogue context and ledger checks."""
import copy
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock
from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

webapp = fixtures.webapp


# Runs the browser script's own stale-recovery step against a small page and server, with no browser.
# Time passes only between page calls, so a save still queued when a call ends is sent before the next one.
STALE_RECOVERY_STEP = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('scripts/playwright-pricing-spatial-context.mjs', 'utf8');
const between = (start, end) => {
  const from = source.indexOf(start);
  assert(from >= 0 && source.indexOf(start, from + 1) < 0, 'step anchor changed: ' + start);
  return source.slice(from + start.length, source.indexOf(end, from));
};
const step = between('"legacy fixture unexpectedly has a retained catalogue row");', '  await page.reload(');
assert(step.includes('const staleRecovery ='), 'the stale-recovery step moved');
const row = 'u1-excluded-match';
async function run({ saveGoesWithTheTick = false } = {}) {
  const server = { version: 1, lineItems: [] };
  let sent = 0;
  const scope = {
    URL, Date, setTimeout, encodeURIComponent,
    quoteSessionDraftSaveTimer: null, quoteSessionDraftSavePromise: null,
    state: { quoteSessionId: 'q', pricingDraftVersion: 1, lineItems: [], quoteBasisSections: [{ lines: [{ id: row, text: 'Light' }] }] },
  };
  const send = () => {
    sent += 1;
    server.lineItems = structuredClone(scope.state.lineItems);
    scope.state.pricingDraftVersion = server.version += 1;
  };
  const session = () => ({ quote_session: { draft_version: server.version, customer_summary: {}, draft_state: { lineItems: structuredClone(server.lineItems) } } });
  const button = { click() {
    scope.state.lineItems = [{ source_basis_line_id: row, reincluded_catalog_selection: 'mark' }];
    scope.quoteSessionDraftSaveTimer = { kind: 'timer', options: { lineDecisions: [row] } };
    if (saveGoesWithTheTick) send();
  } };
  Object.assign(scope, {
    clearQuoteSessionDraftSaveTimer() {
      const pending = scope.quoteSessionDraftSaveTimer;
      scope.quoteSessionDraftSaveTimer = null;
      return pending?.options;
    },
    pendingPricingSelections: () => (scope.state.quoteBasisSections[0].lines[0].text === 'Light' ? [{ source_basis_line_id: row, reinclude: true }] : []),
    fetch: async () => ({ json: async () => session() }),
    buildLineItemNormalizePayload: () => ({ quote_session: {} }),
    fetchPostJsonResponse: async () => { server.version += 1; return { ok: true, json: async () => session() }; },
    refreshLineItemsFromServer: async () => {
      if (scope.state.pricingDraftVersion === server.version) return { status: 200 };
      scope.state.pricingDraftVersion = false;
      return { status: 409 };
    },
  });
  const call = async (action) => {
    if (scope.quoteSessionDraftSaveTimer) { scope.quoteSessionDraftSaveTimer = null; send(); }
    return action();
  };
  Object.assign(scope, {
    page: { evaluate: (action, argument) => call(() => action(argument)) },
    basisControl: async () => ({ click: () => call(() => button.click()), evaluate: (action) => call(() => action(button)) }),
    assertExcludedBasis: async () => {},
    assert: (value, message) => assert(value, message),
  });
  await vm.runInNewContext('(async () => {' + step + '})()', scope);
  return sent;
}
'''


class StaleRecoveryStepTest(unittest.TestCase):
    def run_step(self, check):
        script = STALE_RECOVERY_STEP + '(async () => {' + check + '})().catch(error => {console.error(error); process.exitCode = 1;});'
        result = subprocess.run([fixtures.require_node(self), '-e', script], cwd=fixtures.ROOT,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_slow_runner_never_sends_the_queued_tick_save(self):
        self.run_step("assert.equal(await run(), 0, 'the queued tick save was sent before the second tab saved');")

    def test_step_fails_itself_when_the_tick_save_has_already_gone(self):
        self.run_step("await assert.rejects(run({ saveGoesWithTheTick: true }), /save had already gone before the second tab saved/);")


class PricingSpatialContextTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WebappServerTest('test_ledger_units_share_quantity_basis_only_for_one_to_one_aliases')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_rendered_confirm_partial_refusal_manual_review_and_current_xlsx(self):
        # unittest discovery is a required CI gate after Chromium installation.
        # Match the existing owner-UAT wrapper: missing Playwright is a failure,
        # and require_node fails in CI (only a missing local Node may skip).
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-pricing-spatial-context.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=180,
            )
            receipt = re.compile(r'"(?:deferred_pricing|unmatched_pricing_offer|mac)"\s*:\s*"[a-f0-9]{64}"')
            self.assertFalse(bool(receipt.search(result.stdout + result.stderr)), 'Raw pricing receipt in browser output')
            for evidence_file in Path(evidence_root).rglob('*'):
                if evidence_file.suffix in {'.json', '.log'} and evidence_file.is_file():
                    self.assertFalse(bool(receipt.search(evidence_file.read_text(encoding='utf-8', errors='replace'))),
                                     f'Raw pricing receipt in {evidence_file.name}')
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence['status'], 'PASS')
        # The stale tab is refused by the save that now precedes its selection, so no selection request is stale.
        self.assertEqual(evidence['selectionStatuses'], [200, 200, 200])
        self.assertEqual(evidence['spatialBeforeConfirm']['price'], None)
        self.assertEqual(evidence['saveReopen'], 'PASS')
        self.assertEqual(evidence['excludedReopen'], 'PASS')
        self.assertEqual(evidence['reincludedPricing'], 'PASS')
        self.assertEqual(evidence['staleRecovery'], 'PASS')
        self.assertEqual(evidence['confirmFollowupConflict'], 'PASS')
        self.assertEqual(evidence['preVersionRecovery'], 'PASS')
        self.assertEqual(evidence['exportDraftConflict'], 'PASS')
        self.assertEqual(evidence['spatialPartialRefusal']['mixedStatus'], 200)
        self.assertEqual(evidence['spatialPartialRefusal']['resolvedVideo']['quoted'], '12.00')
        self.assertEqual(evidence['tickOnlyDeferred'], 'PASS')
        self.assertTrue(evidence['deferredReopened'])
        self.assertEqual(evidence['deferredEditorDismissal'], 'PASS')
        self.assertEqual(evidence['xlsx']['status'], 'PASS')
        self.assertEqual(json.loads(evidence['xlsx']['validator'])['bad'], [])

    @staticmethod
    def catalogue():
        return [
            {'id': 'object-a', 'section': 'Objects', 'description': 'nos wooden task seat',
             'unit_hint': 'nos', 'sale_unit_price': 7, 'object_families': ['task_seat'],
             'match_terms': ['task seat']},
            {'id': 'object-b', 'section': 'Objects', 'description': 'nos work desk',
             'unit_hint': 'nos', 'sale_unit_price': 11, 'object_families': ['work_desk'],
             'match_terms': ['work desk']},
        ]

    def test_independent_catalogue_primary_context_matrix(self):
        selected, other = self.catalogue()
        for detail in ('wooden task seats at work desks', 'wooden task seats around the work desks',
                       'wooden task seats beside work desks', 'nos wooden task seat at work desks',
                       'nos. wooden task seat at work desks', 'high-top wooden task seats at work desks'):
            for bracketed in (False, True):
                text = '[ nos wooden task seat ] - ' + detail if bracketed else detail
                with self.subTest(text=text):
                    self.assertFalse(webapp.catalog_line_contradicts_item(text, selected, catalog_items=[selected, other]))
        for detail in ('work desks with wooden task seats', 'work desks without wooden task seats',
                       'wooden task seats and work desks', 'No wooden task seats at work desks',
                       'work desks at wooden task seats', 'work desks for visitor seating',
                       'at work desks', 'wooden task seats, at work desks',
                       'wooden task seats at work desks and cabinets',
                       "wooden task seats aren't at work desks", 'wooden task seats nowhere near work desks',
                       'wooden task seats removed at work desks',
                       'wooden task seats at work desks. Work desks included',
                       'wooden task seats at work desks - work desks supplied',
                       'metal task seats at work desks'):
            text = '[ nos wooden task seat ] - ' + detail
            with self.subTest(text=text):
                self.assertTrue(webapp.catalog_line_contradicts_item(text, selected, catalog_items=[selected, other]))
        self.assertTrue(webapp.catalog_line_contradicts_item(
            '[ nos work desk ] - wooden task seats at work desks', selected, catalog_items=[selected, other]))

    def test_single_terminal_full_stop_preserves_spatial_primary_scope(self):
        selected, other = self.catalogue()
        for detail in ('wooden task seats at work desks.',
                       'nos wooden task seat at work desks.',
                       'nos. wooden task seat at work desks.',
                       'high-top wooden task seats at work desks.'):
            with self.subTest(detail=detail):
                self.assertEqual(webapp.catalog_spatial_context_parts(detail)[1], 'work desks.')
            for bracketed in (False, True):
                text = '[ nos wooden task seat ] - ' + detail if bracketed else detail
                with self.subTest(text=text):
                    self.assertFalse(webapp.catalog_line_contradicts_item(
                        text, selected, catalog_items=[selected, other]))
        for detail in ('wooden task seats at work desks. Work desks supplied',
                       'wooden task seats at work desks. Work desks supplied.',
                       'wooden task seats at work desks..',
                       'wooden task seats at work desks...',
                       'wooden task seats at work desks ...',
                       'wooden task seats at work desks; work desks supplied.',
                       'wooden task seats at work desks - work desks supplied.',
                       'wooden task seats, at work desks.',
                       'wooden task seats at work desks and cabinets.',
                       'No wooden task seats at work desks.'):
            with self.subTest(detail=detail):
                self.assertIsNone(webapp.catalog_spatial_context_parts(detail))
                self.assertTrue(webapp.catalog_line_contradicts_item(
                    '[ nos wooden task seat ] - ' + detail, selected, catalog_items=[selected, other]))
        for bracketed in (False, True):
            detail = 'metal task seats at work desks.'
            text = '[ nos wooden task seat ] - ' + detail if bracketed else detail
            with self.subTest(text=text):
                self.assertTrue(webapp.catalog_line_contradicts_item(
                    text, selected, catalog_items=[selected, other]))

    def test_context_material_cannot_mask_primary_attribute_conflict(self):
        selected, other = self.catalogue()
        other['description'] = 'nos wooden work desk'
        other['match_terms'] = ['wooden work desk']
        for detail, contradiction in (
            ('wooden task seats at wooden work desks', False),
            ('metal task seats at work desks', True),
            ('metal task seats at wooden work desks', True),
        ):
            for bracketed in (False, True):
                text = '[ nos wooden task seat ] - ' + detail if bracketed else detail
                with self.subTest(text=text):
                    self.assertEqual(webapp.catalog_line_contradicts_item(
                        text, selected, catalog_items=[selected, other]), contradiction)

    def selection_payload(self, detail, unit='nos'):
        payload, _ = self.fixture._owner_possible_match_payload(False, detail)
        lookup = webapp.pricing_catalog_runtime_lookup_for_payload(payload, payload['profile_id'])
        item = lookup['synthetic-rentals-synthetic-cafe-chair']
        row = payload['line_items'][0]
        row.update(section=item['section'], description=detail, quantity=3, unit=unit)
        section = payload['quote_basis_sections'][0]
        section['title'] = item['section']
        section['lines'][0].update(text='[ ' + item['description'] + ' ] - ' + detail,
                                   quantity=3, unit=item['unit_hint'], pricing_keyword=item['id'])
        payload['quote_basis'] = webapp.quote_basis_from_sections(payload['quote_basis_sections'])
        return payload, item

    def test_real_selection_normalisation_save_reopen_and_final_brief(self):
        for index, detail in enumerate(('Synthetic cafe chairs at the synthetic round tables',
                                        'nos. Synthetic cafe chair at the synthetic round tables')):
            with self.subTest(detail=detail):
                payload, item = self.selection_payload(detail)
                request, selected = self.fixture._owner_server_selection(payload, item, f'quote-spatial-context-{index}')
                self.assertEqual(selected['selections'][0]['status'], 'selected')
                price = 6.00  # a cafe chair: 4.00 x 1.50
                self.assertEqual(self.fixture._ledger_price(selected['line_items'], 'selected-row'), price)
                request['line_items'] = selected['line_items']
                for _ in range(3):
                    self.fixture._ledger_sync(request)
                    request['line_items'] = webapp.normalize_line_items_for_quote_basis_review(request)
                    self.assertEqual(self.fixture._ledger_price(request['line_items'], 'selected-row'), price)
                self.fixture._ledger_sync(request)
                storage = webapp.LocalSqagStorage()
                storage.create_or_update_quote_session(request)
                reopened = webapp.read_quote_session_metadata(request['quote_session']['session_id'])
                request['line_items'] = json.loads(json.dumps(reopened['draft_state']['lineItems']))
                request['quote_basis_sections'] = reopened['draft_state']['quoteBasisSections']
                self.fixture._ledger_sync(request)
                rows = webapp.normalize_line_items_for_final_brief(request)
                self.assertEqual(self.fixture._ledger_price(rows, 'selected-row'), price)
                self.assertEqual(rows[0]['pricing_basis_amount'], 18.00)  # 3 chairs x 6.00
                # An admitted row cannot use its old grant to hide later contradictory wording.
                bad = copy.deepcopy(request)
                bad['line_items'][0]['description'] = 'Synthetic round tables with synthetic cafe chairs'
                bad['quote_basis_sections'][0]['lines'][0]['text'] = '[ ' + item['description'] + ' ] - Synthetic round tables with synthetic cafe chairs'
                self.fixture._ledger_sync(bad)
                self.assertIsNone(self.fixture._ledger_price(webapp.normalize_line_items_for_final_brief(bad), 'selected-row'))

    def test_versioned_ordinary_selection_rejects_unrelated_draft_changes(self):
        with mock.patch.dict(os.environ, self.fixture._ledger_env()), fixtures.LocalRunnerServer() as runner:
            headers = self.fixture._ledger_runner_headers(runner)
            post = lambda path, body: self.fixture._ledger_post(runner, headers, path, body)
            for unit, expected_status in (("nos", "selected"), ("sqm", "refused")):
                with self.subTest(outcome=expected_status):
                    payload, item = self.selection_payload("Synthetic cafe chairs at the synthetic round tables", unit=unit)
                    session_id = f"quote-ordinary-version-{expected_status}"
                    payload["quote_session"] = {"session_id": session_id}
                    self.fixture._ledger_sync(payload)
                    initial = post("/api/quote-sessions", payload)["body"]["quote_session"]
                    request = {**payload, "expected_draft_version": initial["draft_version"], "pricing_selections": [{
                        "source_basis_line_id": "selected-row", "catalog_item_id": item["id"],
                        "expected_revision": initial["pricing_ledger"]["rows"]["selected-row"],
                    }]}
                    newer = copy.deepcopy(payload)
                    newer["quote_session"]["customer_summary"] = {"project_name": "Synthetic newer tab"}
                    newer["expected_draft_version"] = initial["draft_version"]
                    saved = post("/api/quote-sessions", newer)
                    self.assertEqual(saved["status"], 200)
                    persisted = webapp.read_quote_session_metadata(session_id)
                    stale = post("/api/quote-sessions/pricing-selections", request)
                    self.assertEqual(stale["status"], 409)
                    self.assertEqual(webapp.read_quote_session_metadata(session_id), persisted)
                    current_request = {**request, "quote_session": newer["quote_session"],
                                       "expected_draft_version": saved["body"]["quote_session"]["draft_version"]}
                    current = post("/api/quote-sessions/pricing-selections", current_request)
                    self.assertEqual(current["status"], 200, current["text"][-600:])
                    self.assertEqual(current["body"]["selections"][0]["status"], expected_status)
                    receipt = current["body"]["quote_session"]
                    detail = self.fixture.http_json(runner, "GET", f"/api/quote-sessions/{session_id}", headers=headers)
                    self.assertEqual(receipt["draft_version"], detail["body"]["quote_session"]["draft_version"])

    def test_conditional_draft_commit_preserves_newer_metadata_ledger_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            database_url = f"sqlite:///{(Path(tmp) / 'draft-cas.sqlite3').as_posix()}"
            for artifact_mode in ("database", "object"):
                backend = webapp.InMemoryObjectStorageBackend()
                backend_context = (mock.patch.object(webapp, "configured_object_storage_backend", return_value=backend)
                                   if artifact_mode == "object" else contextlib.nullcontext())
                with self.subTest(artifact_mode=artifact_mode), backend_context, mock.patch.dict(os.environ, {
                    "APP_MODE": "local", webapp.SQAG_ARTIFACT_STORAGE_MODE_ENV_NAME: artifact_mode,
                }):
                    webapp.apply_sqag_storage_migrations(database_url)
                    storage = webapp.DatabaseSqagStorage(database_url, "workspace-draft-cas", "operator", "synthetic-owner")
                    session_id = f"quote-draft-cas-{artifact_mode}"

                    def payload(title, file_key):
                        return {"session_id": session_id, "customer_summary": {"project_name": title},
                                "draft_state": {"workflowStage": "basis_review"},
                                "draft_files": [{"session_file_key": file_key, "name": file_key + ".png",
                                                 "type": "image/png", "data_url": fixtures.SANITIZED_LOGO_DATA_URL}]}

                    create = {**payload("Synthetic initial", "initial"), "expected_draft_version": ""}
                    initial = webapp.save_quote_session_from_browser(create, storage)
                    original = storage._read_quote_session_metadata_for_workspace(session_id)
                    with self.assertRaises(webapp.PricingSelectionConflict):
                        webapp.save_quote_session_from_browser({
                            **payload("Synthetic duplicate creation", "other"), "expected_draft_version": "",
                        }, storage)
                    self.assertEqual(storage._read_quote_session_metadata_for_workspace(session_id), original)
                    newer = {**payload("Synthetic newer", "newer"), "expected_draft_version": initial["draft_version"]}
                    saved = webapp.save_quote_session_from_browser(newer, storage)
                    before = storage._read_quote_session_metadata_for_workspace(session_id)
                    self.assertEqual(before[1][0]["session_file_key"], "newer")
                    self.assertEqual(saved["draft_version"], storage.get_quote_session(session_id, include_draft_state=True)["draft_version"])
                    with self.assertRaises(webapp.PricingSelectionConflict):
                        webapp.save_quote_session_from_browser({**newer, "draft_files": []}, storage)
                    self.assertEqual(storage._read_quote_session_metadata_for_workspace(session_id), before)
                    without_files = {key: value for key, value in newer.items() if key != "draft_files"}
                    saved = webapp.save_quote_session_from_browser({
                        **without_files, "expected_draft_version": saved["draft_version"],
                        "draft_state": {"workflowStage": "details_review"},
                    }, storage)
                    after = storage._read_quote_session_metadata_for_workspace(session_id)
                    self.assertEqual(after[0]["draft_state"]["workflowStage"], "details_review")
                    self.assertEqual(after[1], before[1])
                    before = after
                    if artifact_mode == "object":
                        continue

                    commit = webapp.QuoteDraftPrecondition.persist_database
                    competing = []

                    def interleave_after_read(precondition, connection, workspace, metadata, draft_files):
                        def execute(sql, params):
                            cursor = connection.execute(sql, params)
                            if sql.startswith("select metadata_json, draft_files_json"):
                                previous = cursor.fetchone()
                                with storage.connection() as other:
                                    replacement = copy.deepcopy(before[0])
                                    replacement["customer_summary"]["project_name"] = "Synthetic competing tab"
                                    other.execute(
                                        "update sqag_quote_sessions set metadata_json = ? where workspace_id = ? and session_id = ?",
                                        (json.dumps(replacement), workspace, session_id),
                                    )
                                    other.commit()
                                competing.append(storage._read_quote_session_metadata_for_workspace(session_id))
                                return mock.Mock(fetchone=lambda: previous)
                            return cursor

                        return commit(precondition, mock.Mock(execute=execute), workspace, metadata, draft_files)

                    with mock.patch.object(webapp.QuoteDraftPrecondition, "persist_database", autospec=True,
                                           side_effect=interleave_after_read):
                        with self.assertRaises(webapp.PricingSelectionConflict):
                            webapp.save_quote_session_from_browser({
                                **payload("Synthetic stale follow-up", "stale"), "expected_draft_version": saved["draft_version"],
                            }, storage)
                    self.assertEqual(len(competing), 1)
                    self.assertEqual(storage._read_quote_session_metadata_for_workspace(session_id), competing[0])
                    self.assertEqual(competing[0][0]["pricing_ledger"], before[0]["pricing_ledger"])
                    self.assertEqual(competing[0][1], before[1])

                    raced_id = "quote-draft-create-race"
                    first = {**payload("Synthetic first creator", "first"), "session_id": raced_id,
                             "expected_draft_version": ""}
                    winner = {**payload("Synthetic winning creator", "winner"), "session_id": raced_id}
                    winning_rows = []

                    def insert_before_first(precondition, connection, workspace, metadata, draft_files):
                        storage.create_or_update_quote_session(winner)
                        winning_rows.append(storage._read_quote_session_metadata_for_workspace(raced_id))
                        return commit(precondition, connection, workspace, metadata, draft_files)

                    with mock.patch.object(webapp.QuoteDraftPrecondition, "persist_database", autospec=True,
                                           side_effect=insert_before_first):
                        with self.assertRaises(webapp.PricingSelectionConflict):
                            webapp.save_quote_session_from_browser(first, storage)
                    self.assertEqual(len(winning_rows), 1)
                    self.assertEqual(storage._read_quote_session_metadata_for_workspace(raced_id), winning_rows[0])

    def test_reinclude_requires_current_revision_unchanged_row_and_a_prior_grant(self):
        storage = webapp.LocalSqagStorage()
        for case in ('current', 'stale', 'changed', 'missing', 'missing-version', 'wrong-version', 'reference', 'other-tab-text',
                     'other-tab-section', 'other-tab-identity', 'other-tab-quantity', 'other-tab-unit',
                     'other-tab-item', 'other-tab-commercial', 'other-tab-unrelated', 'other-tab-draft',
                     'duplicate', 'mixed', 'mixed-ordinary-refused', 'legacy', 'legacy-no-ledger', 'legacy-forged',
                     'legacy-missing-seal', 'legacy-stale-seal',
                     'legacy-digest', 'legacy-reference-id', 'legacy-source', 'legacy-unit',
                     'legacy-pending', 'legacy-no-ledger-pending', 'legacy-pending-included', 'legacy-item', 'legacy-quantity', 'legacy-duplicate', 'legacy-alias-row', 'legacy-wrong-scope',
                     'legacy-incoming-reference-id', 'legacy-incoming-digest', 'legacy-top-level-digest'):
            with self.subTest(case=case):
                payload, item = self.selection_payload('Synthetic cafe chairs at the synthetic round tables')
                row_id = payload['line_items'][0]['source_basis_line_id']
                session_id = f'quote-reinclude-{case}'
                if case == 'missing':
                    payload['quote_session'] = {'session_id': session_id}
                    original_revision = 0
                else:
                    payload, selected = self.fixture._owner_server_selection(payload, item, session_id)
                    original_revision = selected['quote_session']['pricing_ledger']['rows'][row_id]
                    payload['line_items'] = selected['line_items']
                self.fixture._ledger_line(payload, row_id)['tag'] = 'Exclude'
                if case == 'legacy-alias-row':
                    self.fixture._ledger_line(payload, row_id)['source_line_item_id'] = 'synthetic-alternate-row'
                self.fixture._ledger_sync(payload)
                recovered = copy.deepcopy(payload['line_items'])
                if case.startswith('legacy'):
                    snapshot = payload['quote_session']['draft_state']['originalAnalysisSnapshot']
                    snapshot.update(quote_basis_sections=copy.deepcopy(payload['quote_basis_sections']), line_items=copy.deepcopy(recovered))
                    snapshot['pricing_analysis_seal'] = webapp.issue_pricing_analysis_seal(
                        payload, recovered, source_units={row_id: recovered[0]['unit']},
                    )
                    if case == 'legacy-forged':
                        snapshot['pricing_analysis_seal']['mac'] = '0' * 64
                    if case == 'legacy-missing-seal':
                        snapshot.pop('pricing_analysis_seal')
                    if case == 'legacy-wrong-scope':
                        seal = snapshot['pricing_analysis_seal']
                        seal['mac'] = webapp.pricing_analysis_seal_mac(
                            webapp.pricing_analysis_seal_key(), 'other-synthetic-scope',
                            {key: value for key, value in seal.items() if key != 'mac'},
                        )
                    original = snapshot['line_items'][0]
                    if case in ('legacy-digest', 'legacy-reference-id', 'legacy-source', 'legacy-unit', 'legacy-item', 'legacy-quantity'):
                        for row in (original, recovered[0]):
                            if case == 'legacy-digest':
                                row['pricing_authority']['catalog_digest'] = 'sha256:' + '0' * 64
                            elif case == 'legacy-reference-id':
                                row['pricing_reference_id'] = 'synthetic-wrong-reference'
                            elif case == 'legacy-source':
                                row['pricing_authority']['catalog_source'] = 'database'
                            elif case == 'legacy-unit':
                                row['pricing_authority']['catalog_unit'] = 'lot'
                            elif case == 'legacy-item':
                                row['pricing_authority']['catalog_item_id'] = 'synthetic-wrong-item'
                            else:
                                row['quantity'] += 1
                    if case == 'legacy-duplicate':
                        snapshot['line_items'].append(copy.deepcopy(original))
                    if case == 'legacy-incoming-reference-id':
                        recovered[0]['pricing_reference_id'] = 'synthetic-wrong-reference'
                    if case == 'legacy-incoming-digest':
                        recovered[0]['pricing_authority']['catalog_digest'] = 'sha256:' + '0' * 64
                    payload['line_items'] = []
                    if case == 'legacy-alias-row':
                        payload['line_items'] = [{**recovered[0], 'source_basis_line_id': 'synthetic-alternate-row'}]
                    self.fixture._ledger_sync(payload)
                acknowledged = storage.create_or_update_quote_session(payload)
                saved = webapp.read_quote_session_metadata(session_id)
                if case == 'legacy-stale-seal':
                    seal = saved['draft_state']['originalAnalysisSnapshot']['pricing_analysis_seal']
                    saved['pricing_ledger']['analysis'] = {'issued_at': seal['issued_at'] + 1}
                    saved = webapp.write_quote_session_metadata(saved)
                    acknowledged = storage.get_quote_session(session_id, include_draft_state=True)
                if case in ('legacy-no-ledger', 'legacy-no-ledger-pending'):
                    saved.pop('pricing_ledger')
                    webapp.write_quote_session_metadata(saved)
                    acknowledged = storage.get_quote_session(session_id, include_draft_state=True)
                if case == 'legacy-no-ledger':
                    # Recovery authority comes from saved evidence, even if the browser omits it.
                    payload['quote_session']['draft_state']['originalAnalysisSnapshot'].pop('pricing_analysis_seal')
                if case == 'reference':
                    ledger = copy.deepcopy(saved['pricing_ledger'])
                    ledger['rows'][row_id]['grant']['catalog_digest'] = 'sha256:' + '0' * 64
                    webapp.write_quote_session_pricing_ledger(storage, session_id, saved, ledger)
                    saved = webapp.read_quote_session_metadata(session_id)
                payload['line_items'] = copy.deepcopy(saved['draft_state']['lineItems'])
                payload['quote_basis_sections'] = copy.deepcopy(saved['draft_state']['quoteBasisSections'])
                if case.startswith('legacy'):
                    payload['line_items'] = recovered
                if case in ('legacy-pending', 'legacy-no-ledger-pending', 'legacy-pending-included'):
                    # The tick is saved before Confirm (Dashboard, leaving, autosave): the row as it was
                    # excluded, with the tick on it. Saving it as included would end the proof.
                    pending = copy.deepcopy(payload)
                    pending['line_items'][0]['reincluded_catalog_selection'] = 'synthetic-browser-intent'
                    if case == 'legacy-pending-included':
                        self.fixture._ledger_line(pending, row_id)['tag'] = 'Include'
                    self.fixture._ledger_sync(pending)
                    acknowledged = storage.create_or_update_quote_session(pending)
                    saved = webapp.read_quote_session_metadata(session_id)
                if case.startswith('other-tab'):
                    newer = copy.deepcopy(payload)
                    newer_line = self.fixture._ledger_line(newer, row_id)
                    if case == 'other-tab-commercial':
                        newer['quote_session']['customer_summary'] = {'project_name': 'Synthetic newer project'}
                    elif case == 'other-tab-unrelated':
                        newer['quote_basis_sections'].append({'id': 'synthetic-other', 'title': 'Synthetic other',
                            'lines': [{'id': 'synthetic-other-row', 'tag': 'Exclude', 'text': 'Synthetic later line'}]})
                    elif case == 'other-tab-section':
                        newer['quote_basis_sections'][0]['id'] += '-moved'
                    elif case == 'other-tab-text':
                        newer_line['text'] += ' for another position'
                    elif case != 'other-tab-draft':
                        key, value = {'identity': ('id', 'other-id'), 'quantity': ('quantity', 20),
                                      'unit': ('unit', 'sets'), 'item': ('pricing_keyword', 'other-item')}[case[10:]]
                        newer_line[key] = value
                    self.fixture._ledger_sync(newer)
                    if case == 'other-tab-draft':
                        newer['quote_session']['draft_state']['workflowStage'] = 'basis_review'
                    with mock.patch.object(webapp, 'utc_timestamp', return_value=saved['updated_at']):
                        updated = storage.create_or_update_quote_session(newer)
                    if case in ('other-tab-commercial', 'other-tab-unrelated', 'other-tab-draft'):
                        self.assertEqual(updated['pricing_ledger']['rows'][row_id], acknowledged['pricing_ledger']['rows'][row_id])
                        self.assertNotEqual(updated['draft_version'], acknowledged['draft_version'])
                line = self.fixture._ledger_line(payload, row_id)
                line['tag'] = 'Include'
                if case in ('changed', 'mixed'):
                    line['text'] += ' for another position'
                if case == 'current':
                    payload['line_items'][0]['catalog_unit_price'] = 999
                if case in ('current', 'legacy', 'legacy-no-ledger', 'legacy-pending', 'legacy-no-ledger-pending'):
                    payload['line_items'][0]['reincluded_catalog_selection'] = 'synthetic-browser-intent'
                if case == 'duplicate':
                    payload['line_items'].append(copy.deepcopy(payload['line_items'][0]))
                self.fixture._ledger_sync(payload)
                if case != 'missing-version':
                    payload['expected_draft_version'] = '0' * 64 if case == 'wrong-version' else acknowledged.get('draft_version')
                if case == 'legacy-top-level-digest':
                    payload['line_items'][0]['pricing_authority']['catalog_digest'] = 'sha256:' + '0' * 64
                request = {'source_basis_line_id': row_id, 'catalog_item_id': item['id'], 'reinclude': True,
                           'expected_revision': original_revision if case == 'stale' else
                           webapp.public_pricing_ledger(saved)['rows'].get(row_id, 0)}
                selections = [request]
                if case in ('mixed', 'mixed-ordinary-refused'):
                    independent = 'independent-row'
                    payload['line_items'].append({**payload['line_items'][0], 'source_basis_line_id': independent,
                                                  'pricing_authority': {'variant': 'none'}})
                    if case == 'mixed-ordinary-refused':
                        payload['line_items'][-1]['unit'] = 'lot'
                    payload['quote_basis_sections'][0]['lines'].append({**line, 'id': independent})
                    self.fixture._ledger_sync(payload)
                    selections.insert(0, {'source_basis_line_id': independent,
                                          'catalog_item_id': item['id'],
                                          'expected_revision': 0})
                self.assertIsNone(self.fixture._ledger_price(webapp.normalize_line_items_for_quote_basis_review(payload), row_id))
                persisted = webapp.read_quote_session_metadata(session_id)
                if case in ('current', 'legacy', 'legacy-no-ledger', 'legacy-pending', 'legacy-no-ledger-pending', 'mixed-ordinary-refused'):
                    with mock.patch.object(webapp, 'write_quote_session_metadata', wraps=webapp.write_quote_session_metadata) as writes:
                        result = webapp.apply_pricing_selections(payload, selections, storage)
                        self.assertEqual(writes.call_count, 1)
                    expected = [{'source_basis_line_id': row_id, 'status': 'selected'}]
                    if case == 'mixed-ordinary-refused':
                        expected.insert(0, {'source_basis_line_id': independent, 'status': 'refused', 'reason': 'unit_review_required'})
                        self.assertIsNone(self.fixture._ledger_price(result['line_items'], independent))
                    self.assertEqual(result['selections'], expected)
                    self.assertEqual(self.fixture._ledger_price(result['line_items'], row_id), 6.00)  # 4.00 x 1.50
                    committed = webapp.read_quote_session_metadata(session_id)
                    self.assertNotIn('reincluded_catalog_selection', committed['draft_state']['lineItems'][0])
                else:
                    for _ in range(2):
                        with self.assertRaises(webapp.PricingSelectionConflict):
                            webapp.apply_pricing_selections(payload, selections, storage)
                        self.assertTrue(webapp.read_quote_session_metadata(session_id) == persisted,
                                        'refused re-inclusion changed the saved quote')

    def test_a_selection_request_holds_every_line_of_a_long_quote(self):
        def entries(count, ordinary=0):
            return [{'source_basis_line_id': f'synthetic-row-{i}', 'catalog_item_id': 'synthetic-item',
                     'expected_revision': 0, 'reinclude': i >= ordinary} for i in range(count)]

        for count, ordinary in ((1, 0), (201, 0), (101, 101), (1000, 500), (1000, 1000)):
            with self.subTest(count=count, ordinary=ordinary):
                self.assertEqual(len(webapp.pricing_selection_requests(entries(count, ordinary)) or []), count)
        self.assertIsNone(webapp.pricing_selection_requests([]))
        duplicate = entries(2)
        duplicate[1]['source_basis_line_id'] = duplicate[0]['source_basis_line_id']
        self.assertIsNone(webapp.pricing_selection_requests(duplicate))
        for key, value in (('reinclude', 1), ('expected_revision', True), ('catalog_item_id', ''),
                           ('catalog_item_id', ['synthetic-item'])):
            [entry] = entries(1)
            self.assertIsNone(webapp.pricing_selection_requests([{**entry, key: value}]))

    def test_browser_sends_whole_batches_and_adopts_only_a_complete_acknowledgement(self):
        harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const app = fs.readFileSync("webapp/static/app.js", "utf8");
let state, response, calls, recoveryCopies, quoteSessionDraftSaveTimer;
const quoteSessionDraftSavePromise = null;
const browserRecoveryEpoch = 0;
const sessionId = "quote-synthetic";
const baseline = "a".repeat(64);
const acknowledged = "b".repeat(64);
const safeQuoteSessionId = (id) => id;
const isPlainObject = (value) => value && typeof value === "object" && !Array.isArray(value);
const quoteSessionDraftStateCanSave = () => true;
const normalizeBasisTag = (tag) => tag;
const reincludedCatalogueSelectionKey = (_line, _section, row) => row.source_basis_line_id;
// The pricing reference now: a price taken from another version of it is no longer proven, as on the page.
let currentReference = null;
const oldPrice = "sha256:" + "0".repeat(64), newPrice = "sha256:" + "1".repeat(64);
const currentPricingReference = () => currentReference;
const pricingReferenceAuthorityBasis = (reference) => reference && { digest: reference.digest_sha256 };
const outputPriceAuthority = (row) => (row.pricing_authority?.catalog_digest === oldPrice && currentReference?.digest_sha256 === newPrice
  ? null : row.pricing_authority);
const serverQuoteCommercialReviewFromResponse = (data) => data?.quoteCommercialReview || null;
const ownAnswer = (_url, result) => result;
const buildLineItemNormalizePayload = () => ({line_items: structuredClone(state.lineItems)});
const normalizeLineItem = (row) => row;
const pricingAuthorityPrice = (authority) => authority?.price ?? null;
const retainExcludedBasisPricingRows = (rows) => rows;
const clearQuoteSessionDraftSaveTimer = () => ({});
const saveSessionState = () => recoveryCopies.push(structuredClone(state));
const quoteSessionSaveFailureFrom = ({status, data}) => ({status, limit_message: data.limit_message || ""});
let autosaves = null; // Counted where one is safe.
let notedUnsaved = 0; // A refused request leaves work unsaved, so no message may say that the rest is saved (#209).
const refusedQuoteSave = { hold() { notedUnsaved += 1; } };
// Which saves are this page's own (#209) is covered by tests/test_quote_page_saves.py and tests/test_leaving_the_page_browser.py.
const ownQuoteSaves = { page: "page-1", send: () => ({ headers: {} }), answered() {}, accepted() {}, copyWritten() {}, restore() {}, coversRestoredCopy() {}, forget() {}, unanswered: () => null, changeIsUnheard: () => false };
const recoveryAcknowledgement = () => null, forgetRecoveryAcknowledgedDraft = () => {};
const queueQuoteSessionDraftStateSave = () => (autosaves === null ? assert.fail("unsafe autosave") : autosaves += 1);
const commitActiveOutputEditor = () => "idle";
const recordSavedExclusions = () => {};
const withoutReincludedSelection = ({ reincluded_catalog_selection, ...row }) => row;
const normalizeOutputRow = normalizeLineItem;
// Typed prices of another currency have their own test (tests/test_changed_reference_prices.py).
const withTypedPricesInOtherCurrency = (rows) => rows;
const buildPricingAuthority = (variant) => ({variant});
let draftSaves, draftSaveAnswer;
const saveQuoteSessionDraftState = async ({ saveFailure }) => {
  draftSaves += 1;
  if (draftSaveAnswer.failure) saveFailure.failure = draftSaveAnswer.failure;
  return draftSaveAnswer.session;
};
const postJson = async (path, payload) => {
  assert.equal(path, payload.pricing_selections ? "/api/quote-sessions/pricing-selections" : "/api/line-items/normalize");
  calls.push(payload);
  return typeof response === "function" ? response(payload) : response;
};
// The tab's recovery acknowledgement (#209) is covered by the rendered tab test.
function setRecoveryAcknowledgedDraft() {}
function recoveryDraftFingerprint() { return ""; }
const draftFileContents = { listIsOwed: () => false, onStanding() {} };
function extract(start, end) {
  const first = app.indexOf(start);
  const last = app.indexOf(end, first);
  assert(first >= 0 && last > first);
  return app.slice(first, last);
}
eval(extract("function numberOrNull", "\nfunction ") + extract("function heldBecause", "\n}\n") + "\n}\n"
  + extract("function currentReinclusionRows", "// Saved drafts keep a line")
  + extract("function validQuoteDraftVersion", "function captureOriginalAnalysisSnapshot")
  + extract("function pricedRowsAreComplete", "async function applySessionData")
  + extract("function pendingPricingSelections", "function openBlockingClarifications"));
function setup(count, ordinary = 0, version = baseline) {
  const ids = Array.from({length: count}, (_, index) => "synthetic-row-" + index);
  const pricing_ledger = {revision: 8, rows: Object.fromEntries(ids.map((id) => [id, 4]))};
  const selections = ids.map((id) => ({source_basis_line_id: id, status: "selected"}));
  const line_items = ids.map((id) => ({source_basis_line_id: id,
    pricing_authority: {variant: "catalog", catalog_item_id: "synthetic-item", price: 12}}));
  response = {ok: true, data: {status: "normalized", line_items, selections,
    quote_session: {session_id: sessionId, draft_version: acknowledged, pricing_ledger}}};
  state = {quoteSessionId: sessionId, pricingDraftVersion: version, pricingLedgerRevisions: {[sessionId]: {}},
    outputRows: [], originalOutputRows: [], lineItems: line_items.map((row, index) => index < ordinary
      ? {...row, pricing_authority: {variant: "none"}} : {...row, reincluded_catalog_selection: row.source_basis_line_id}),
    quoteBasisSections: [{lines: ids.map((id) => ({id, tag: "Include", pricing_keyword: "synthetic-item"}))}]};
  calls = [];
  draftSaves = 0;
  draftSaveAnswer = { session: { session_id: sessionId } };
  recoveryCopies = [];
  quoteSessionDraftSaveTimer = null;
}
(async () => {
  for (const [count, ordinary] of [[100, 0], [201, 0], [600, 300]]) {
    setup(count, ordinary);
    assert((await refreshLineItemsFromServer()).ok);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].expected_draft_version, baseline);
    assert.equal(draftSaves, 1, "the draft on screen is saved before its re-included lines are sent");
    assert.equal(calls[0].pricing_selections.length, count);
    assert.equal(calls[0].pricing_selections.filter((entry) => entry.reinclude).length, count - ordinary);
    assert.equal(state.pricingDraftVersion, acknowledged);
    // The copy written as the request goes out keeps the version, for a refresh meanwhile (#209).
    assert.equal(recoveryCopies[0].pricingDraftVersion, baseline);
  }
  // One Confirm asks for every catalogue price, however many (#445). The server here prices what it was asked
  // for so far; `held` rows come back without the price the page sent them with until they are asked for.
  const answering = ({ held = [], refused = [], failAt = 0 } = {}) => {
    const granted = new Set(state.lineItems.filter((row) => row.pricing_authority.variant === "catalog" && !held.includes(row.source_basis_line_id))
      .map((row) => row.source_basis_line_id));
    const rows = {};
    response = (payload) => {
      if (failAt && calls.length === failAt) return {ok: false, data: {fetch_failed: true}};
      const selections = (payload.pricing_selections || []).map(({source_basis_line_id}) => ({source_basis_line_id,
        ...(refused.includes(source_basis_line_id) ? {status: "refused", reason: "unit_review_required"} : {status: "selected"})}));
      selections.filter((entry) => entry.status === "selected").forEach((entry) => granted.add(entry.source_basis_line_id));
      state.lineItems.forEach((row) => { rows[row.source_basis_line_id] = calls.length + 4; });
      return {ok: true, data: {status: "normalized", selections,
        line_items: payload.line_items.map((row) => ({source_basis_line_id: row.source_basis_line_id, pricing_authority: granted.has(row.source_basis_line_id)
          ? {variant: "catalog", catalog_item_id: "synthetic-item", price: 12} : {variant: "historical"}})),
        quote_session: {session_id: sessionId, draft_version: String(calls.length).repeat(64), pricing_ledger: {revision: 8 + calls.length, rows: {...rows}}}}};
    };
  };
  const asked = () => calls.map((call) => call.pricing_selections.length);
  const unpriced = () => state.lineItems.filter((row) => row.pricing_authority.variant !== "catalog").map((row) => row.source_basis_line_id);
  setup(230, 230);
  answering({ refused: ["synthetic-row-3", "synthetic-row-120"] });
  assert((await refreshLineItemsFromServer()).ok);
  assert.deepEqual(asked(), [230]);
  assert.deepEqual(unpriced(), ["synthetic-row-3", "synthetic-row-120"]);
  assert.deepEqual(state.pricingIssues.map((issue) => issue.source_basis_line_id), ["synthetic-row-3", "synthetic-row-120"]);
  // A row Reset Draft put back from the last Confirm, whose price the quote no longer holds, is asked for, once. A row
  // the last Confirm did not price (its line was ticked back in and refused), and one staff priced, are not.
  setup(5, 1);
  state.lineItems = state.lineItems.map(withoutReincludedSelection);
  state.lineItems[4].pricing_authority = {variant: "manual", price: 5};
  state.originalOutputRows = state.lineItems.filter((row) => row.source_basis_line_id !== "synthetic-row-2");
  answering({ held: ["synthetic-row-1", "synthetic-row-2"] });
  assert((await refreshLineItemsFromServer()).ok);
  assert.deepEqual(calls.map((call) => call.pricing_selections.map((entry) => entry.source_basis_line_id)), [["synthetic-row-0"], ["synthetic-row-1"]]);
  assert.deepEqual(calls.map((call) => call.expected_draft_version), [baseline, "1".repeat(64)]);
  assert.deepEqual(unpriced(), ["synthetic-row-2", "synthetic-row-4"]);
  // The pricing reference changed before the quote's first Confirm went through (#250): its rows still hold the old
  // prices and no Confirm ever priced them. The one press brings the new price of every such row, a line ticked back in
  // before the change included, and of no row whose price is still the current one.
  const askedRows = () => calls.map((call) => (call.pricing_selections || []).map((entry) => entry.source_basis_line_id));
  const priceChanged = (count, ordinary, { ticked = [], digest = oldPrice } = {}) => {
    setup(count, ordinary);
    currentReference = { digest_sha256: newPrice };
    state.lineItems = state.lineItems.map((row) => ({ ...(ticked.includes(row.source_basis_line_id) ? row : withoutReincludedSelection(row)),
      pricing_authority: { ...row.pricing_authority, ...(row.pricing_authority.variant === "catalog" ? { catalog_digest: digest } : {}) } }));
    answering({ held: state.lineItems.map((row) => row.source_basis_line_id) });
  };
  for (const [name, count, ordinary, options, expected] of [
    ["nothing chosen", 3, 0, {}, [[], ["synthetic-row-0", "synthetic-row-1", "synthetic-row-2"]]],
    ["one Possible Match chosen", 3, 1, {}, [["synthetic-row-0"], ["synthetic-row-1", "synthetic-row-2"]]],
    ["a line ticked back in", 2, 0, { ticked: ["synthetic-row-1"] }, [[], ["synthetic-row-0", "synthetic-row-1"]]],
  ]) {
    priceChanged(count, ordinary, options);
    assert((await refreshLineItemsFromServer()).ok, name);
    assert.deepEqual(askedRows(), expected, name);
    assert.deepEqual(unpriced(), [], name);
  }
  priceChanged(3, 1, { digest: newPrice });
  assert((await refreshLineItemsFromServer()).ok);
  assert.deepEqual(askedRows(), [["synthetic-row-0"]], "a row priced from the reference as it is now is asked for");
  currentReference = null;
  // A later request that fails is a Confirm that failed: Output and what was typed there stay.
  setup(3, 1);
  state.lineItems = state.lineItems.map(withoutReincludedSelection);
  state.originalOutputRows = state.lineItems;
  state.outputRows = [{source_basis_line_id: "synthetic-row-0"}];
  answering({ held: ["synthetic-row-1"], failAt: 2 });
  autosaves = 0;
  assert(!(await refreshLineItemsFromServer()).ok);
  autosaves = null;
  assert.deepEqual(asked(), [1, 1]);
  // It got no answer: the quote stays open at the version of the request before it (#209).
  assert.equal(state.pricingDraftVersion, "1".repeat(64));
  assert.deepEqual(state.outputRows, [{source_basis_line_id: "synthetic-row-0"}]);
  setup(2, 1);
  Object.assign(response.data.selections[0], {status: "refused", reason: "unit_review_required"});
  response.data.line_items[0].pricing_authority = {variant: "none"};
  assert((await refreshLineItemsFromServer()).ok);
  assert.equal(state.pricingDraftVersion, acknowledged);
  assert.deepEqual(state.pricingIssues, [{source_basis_line_id: "synthetic-row-0", reason: "unit_review_required"}]);
  assert.equal(state.lineItems[0].pricing_authority.variant, "none");
  setup(2, 2);
  response.data.quote_session.draft_version = baseline;
  state.pricingLedgerRevisions[sessionId] = structuredClone(response.data.quote_session.pricing_ledger.rows);
  assert((await refreshLineItemsFromServer()).ok);
  assert.equal(state.pricingDraftVersion, baseline);
  for (const failure of ["stale", "unknown-reason", "refused-reinclude", "wrong-id", "stale-revision",
    "malformed-revision", "missing-data", "network", "refused-with-unknown-row", "refused-with-stale", "no-baseline", "missing-row",
    "ordinary-authority", "ordinary-item", "ordinary-duplicate", "ordinary-refusal-conflicts", "same-version-advanced"]) {
    setup(2, 1, failure === "no-baseline" ? "" : baseline);
    const ledger = response.data.quote_session.pricing_ledger;
    if (failure === "unknown-reason") Object.assign(response.data.selections[0], {status: "refused", reason: "stale"});
    if (failure === "refused-reinclude") Object.assign(response.data.selections[1], {status: "refused", reason: "unit_review_required"});
    if (failure === "wrong-id") response.data.selections[0].source_basis_line_id = "synthetic-row-1";
    if (failure === "stale-revision") ledger.rows["synthetic-row-1"] = 0;
    if (failure === "malformed-revision") ledger.rows["synthetic-row-0"] = "4";
    if (failure === "same-version-advanced") response.data.quote_session.draft_version = baseline;
    if (failure === "missing-data") delete response.data;
    if (failure === "missing-row") response.data.line_items.pop();
    if (failure === "ordinary-authority") delete response.data.line_items[0].pricing_authority;
    if (failure === "ordinary-item") response.data.line_items[0].pricing_authority.catalog_item_id = "synthetic-other";
    if (failure === "ordinary-duplicate") response.data.line_items.push(structuredClone(response.data.line_items[0]));
    if (failure === "ordinary-refusal-conflicts") Object.assign(response.data.selections[0], {status: "refused", reason: "unit_review_required"});
    if (failure === "stale") response = {ok: false, status: 409, data: {...response.data, status: "conflict"}};
    if (failure.startsWith("refused-with")) response = {ok: false, status: 409, data: {status: "conflict", selections: [
      {source_basis_line_id: "synthetic-row-1", status: "refused", reason: failure === "refused-with-stale" ? "stale" : "ineligible"},
      ...(failure === "refused-with-unknown-row" ? [{source_basis_line_id: "synthetic-row-9", status: "refused", reason: "ineligible"}] : [])]}};
    if (failure === "network") response = {ok: false, data: {fetch_failed: true}};
    const before = structuredClone(state.lineItems);
    // No answer: the quote stays open, and staff can press Confirm again (#209).
    const open = failure === "network";
    autosaves = open ? 0 : null;
    assert(!(await refreshLineItemsFromServer()).ok);
    assert.equal(state.pricingDraftVersion, open ? baseline : false, failure);
    assert.deepEqual(state.pricingLedgerRevisions[sessionId], {});
    assert.deepEqual(state.lineItems, before);
    assert(!(await refreshLineItemsFromServer()).ok);
    assert.equal(calls.length, failure === "no-baseline" ? 0 : open ? 2 : 1, failure);
    autosaves = null;
  }
  // Refused before anything was saved: the version and every line stay, only the refused row loses its selection.
  // An older Output that still holds them keeps the others' prices only.
  setup(3, 1);
  state.outputRows = state.originalOutputRows = response.data.line_items;
  response = {ok: false, status: 409, data: {status: "conflict", selections: [
    {source_basis_line_id: "synthetic-row-2", status: "refused", reason: "reference_changed"}]}};
  const refused = await refreshLineItemsFromServer();
  assert.deepEqual(refused.data.refused_reinclusions, [{source_basis_line_id: "synthetic-row-2", reason: "reference_changed"}]);
  assert.equal(state.pricingDraftVersion, baseline);
  assert.deepEqual(state.pricingIssues, refused.data.refused_reinclusions);
  assert.deepEqual(state.lineItems.map((row) => Boolean(row.reincluded_catalog_selection)), [false, true, false]);
  [state.outputRows, state.originalOutputRows].forEach((held) => assert.deepEqual(held.map((row) => row.pricing_authority.variant), ["catalog", "catalog", "historical"]));
  assert.equal(recoveryCopies.at(-1).pricingDraftVersion, baseline);
  // The server found a line undecided and saved nothing: the quote stays open at its version with every line, and the
  // edits the request was to carry are saved after it.
  setup(2, 2);
  response = {ok: false, status: 409, data: {status: "conflict", reason_code: "quote_draft_stale", basis_undecided: true}};
  const rows = structuredClone(state.lineItems);
  autosaves = 0;
  assert.equal((await refreshLineItemsFromServer()).data.basis_undecided, true);
  assert.equal(state.pricingDraftVersion, baseline);
  assert.equal(recoveryCopies.at(-1).pricingDraftVersion, baseline);
  assert.deepEqual(state.lineItems, rows);
  assert.equal(autosaves, 1);
  autosaves = null;
  // Refused before anything was saved because the pricing reference changed, or for an exchange rate it cannot use: the
  // quote stays open at its version, so staff follow the message and press Confirm again instead of reopening it (#250).
  for (const [name, data] of [["review", {quoteCommercialReview: {reason_code: "pricing_reference_digest_mismatch"}}],
    ["exchange rate", {reason_code: "exchange_rate_invalid"}]]) {
    for (const [ordinary, saves] of [[2, 1], [1, 0]]) {
      setup(2, ordinary);
      response = {ok: false, status: 400, data: {status: "blocked", ...data}};
      const kept = structuredClone(state.lineItems);
      autosaves = 0;
      assert(!(await refreshLineItemsFromServer()).ok);
      assert.equal(state.pricingDraftVersion, baseline, name);
      assert.equal(recoveryCopies.at(-1).pricingDraftVersion, baseline, name);
      assert.deepEqual(state.lineItems, kept, name);
      assert.equal(autosaves, saves, name);
      autosaves = null;
    }
  }
  // Over a size limit: refused before anything was saved, so the page keeps its version, every line and the server's words.
  setup(2, 1);
  response = {ok: false, status: 413, data: {status: "blocked", limit_message: "Too long."}};
  assert.equal((await refreshLineItemsFromServer()).data.quote_session_save_failure.limit_message, "Too long.");
  assert.equal(state.pricingDraftVersion, baseline);
  assert(state.lineItems[1].reincluded_catalog_selection);
  // Too many requests in a short time: refused before anything was saved too, so the same press works a minute later (#445).
  // So is a request that is not valid, one after the session ended, and one for a quote that is gone.
  for (const [ordinary, saves, status] of [429, 400, 401, 404].flatMap((code) => [[2, 1, code], [1, 0, code]])) {
    setup(2, ordinary);
    response = {ok: false, status, data: {status: "blocked"}};
    const kept = structuredClone(state.lineItems);
    autosaves = notedUnsaved = 0;
    assert.equal((await refreshLineItemsFromServer()).status, status);
    assert.equal(notedUnsaved, 1, status + " leaves work that is not saved");
    assert.equal(state.pricingDraftVersion, baseline, status + " does not stop the page saving the quote");
    assert.equal(recoveryCopies.at(-1).pricingDraftVersion, baseline);
    assert.deepEqual(state.lineItems, kept);
    assert.equal(autosaves, saves);
    autosaves = null;
  }
  // No answer, or a server that failed: nobody can tell whether the quote was saved, so the page goes on from the version
  // it has, and the next save goes on from this request when it did save (#209). A quote changed elsewhere is held, and an
  // answer the page cannot use keeps its own reason (#445).
  for (const [name, answer, version, why] of [["no answer", {ok: false, data: {fetch_failed: true}}, baseline, ""],
    ["server failure", {ok: false, status: 503, data: {status: "failed"}}, baseline, ""],
    ["changed elsewhere", {ok: false, status: 409, data: {status: "conflict"}}, false, ""],
    ["unusable answer", {ok: true, status: 200, data: {}}, false, "INTERNAL_ERROR"]]) {
    setup(2, 1);
    let onItsWay;
    response = () => { onItsWay = recoveryCopies.at(-1); return answer; };
    notedUnsaved = 0;
    autosaves = version ? 0 : null;
    assert(!(await refreshLineItemsFromServer()).ok, name);
    autosaves = null;
    assert.equal(onItsWay.pricingDraftVersion, baseline, name);
    assert.equal(state.pricingDraftVersion, version, name);
    assert.equal(state.quoteSaveUnanswered || "", why, name);
    assert.equal(recoveryCopies.at(-1).pricingDraftVersion, version, name);
    assert.equal(recoveryCopies.at(-1).quoteSaveUnanswered || "", why, name);
    if (version) assert.equal(notedUnsaved, 1, name + " leaves work that may not be saved");
  }
  // A draft that cannot be saved holds Confirm with that reason; nothing is sent and the lines stay.
  setup(2, 1);
  draftSaveAnswer = { session: null, failure: { status: 0, fetch_failed: true } };
  const unsaved = await refreshLineItemsFromServer();
  assert.equal(unsaved.ok, false);
  assert.equal(unsaved.data.quote_session_save_failure.fetch_failed, true);
  assert.equal(calls.length, 0);
  assert.equal(state.pricingDraftVersion, baseline);
  assert(state.lineItems[1].reincluded_catalog_selection);
  // A line changed beyond its quantity after the tick goes to Confirm as an ordinary line, not as a dead end.
  setup(2, 1);
  state.quoteBasisSections[0].lines[1].tag = "Custom";
  state.quoteBasisSections[0].lines[1].custom_pricing = true;
  response.data.selections = response.data.selections.slice(0, 1);
  await refreshLineItemsFromServer();
  assert.deepEqual(calls[0].pricing_selections.map((entry) => entry.source_basis_line_id), ["synthetic-row-0"]);
  assert.notEqual(state.pricingDraftVersion, false);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
        result = subprocess.run([fixtures.require_node(self), '-'], input=harness, text=True, capture_output=True,
                                cwd=fixtures.ROOT, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_full_reinclude_batch_commits_all_rows_in_one_request(self):
        with mock.patch.dict(os.environ, self.fixture._ledger_env()), fixtures.LocalRunnerServer() as runner:
            headers = self.fixture._ledger_runner_headers(runner)
            for count, ordinary in ((100, 0), (201, 0), (500, 250)):
                with self.subTest(count=count, ordinary=ordinary):
                    payload, item = self.selection_payload('Synthetic cafe chairs at the synthetic round tables')
                    session_id = f'quote-bulk-{count}-{ordinary}'
                    payload['quote_session'] = {'session_id': session_id}
                    row = payload['line_items'][0]
                    [section] = payload['quote_basis_sections']
                    [line] = section['lines']
                    reference = webapp.exact_pricing_reference_authority(payload)
                    row_ids = [f'synthetic-row-{index}' for index in range(count)]
                    payload['line_items'] = [
                        {**row, 'source_basis_line_id': row_id, 'pricing_keyword': item['id']} for row_id in row_ids
                    ]
                    for index, row in enumerate(payload['line_items']):
                        row['pricing_authority'] = webapp.build_pricing_authority(
                            'none' if index < ordinary else 'catalog', row,
                            price=webapp.pricing_reference_sale_unit_price(item),
                            reference_authority=reference, catalog_item=item,
                        )
                    section['lines'] = [{**line, 'id': row_id, 'tag': 'Confirm'} for row_id in row_ids]
                    payload['pricing_analysis_seal'] = webapp.issue_pricing_analysis_seal(
                        payload, payload['line_items'], source_units={row_id: 'nos' for row_id in row_ids},
                    )
                    storage = webapp.LocalSqagStorage()
                    storage.create_or_update_quote_session(self.fixture._ledger_sync(payload))
                    for line in section['lines'][ordinary:]:
                        line['tag'] = 'Exclude'
                    saved = storage.create_or_update_quote_session(self.fixture._ledger_sync(payload))
                    for line in section['lines']:
                        line['tag'] = 'Include'
                    self.fixture._ledger_sync(payload)
                    payload['expected_draft_version'] = saved['draft_version']
                    payload['pricing_selections'] = [
                        {'source_basis_line_id': row_id, 'catalog_item_id': item['id'],
                         'expected_revision': saved['pricing_ledger']['rows'][row_id], 'reinclude': index >= ordinary}
                        for index, row_id in enumerate(row_ids)
                    ]
                    route = '/api/quote-sessions/pricing-selections'
                    if ordinary:
                        before = webapp.read_quote_session_metadata(session_id)
                        selections = payload['pricing_selections']
                        invalid_batches = [
                            [*selections[:-1], selections[0]],
                            [*selections[:-1], {**selections[-1], 'expected_revision': '1'}],
                        ]
                        for invalid in invalid_batches:
                            response = self.fixture._ledger_post(runner, headers, route, {**payload, 'pricing_selections': invalid})
                            self.assertEqual(response['status'], 400)
                            self.assertEqual(webapp.read_quote_session_metadata(session_id), before)
                    with mock.patch.object(webapp, 'write_quote_session_metadata', wraps=webapp.write_quote_session_metadata) as writes:
                        self.fixture.reset_rate_limit_state()
                        response = self.fixture.http_json(runner, 'POST', route, body=payload, headers=headers, timeout=40)
                        self.assertEqual(response['status'], 200, response['text'][-500:])
                        self.assertEqual(writes.call_count, 1)
                    body = response['body']
                    self.assertEqual(body['selections'], [
                        {'source_basis_line_id': row_id, 'status': 'selected'} for row_id in row_ids
                    ])
                    reopened = storage.get_quote_session(session_id, include_draft_state=True)
                    self.assertEqual(reopened['draft_version'], body['quote_session']['draft_version'])
                    self.assertEqual(len(reopened['draft_state']['lineItems']), count)
                    expected_amounts = dict.fromkeys(row_ids, 18.00)  # 3 chairs x 6.00
                    self.assertEqual({row['source_basis_line_id']: row['pricing_basis_amount'] for row in body['line_items']},
                                     expected_amounts)
                    if count == 201:
                        final_rows = webapp.normalize_line_items_for_final_brief(payload)
                        self.assertEqual({row['source_basis_line_id']: row['pricing_basis_amount'] for row in final_rows},
                                         expected_amounts)

    def test_bracket_label_and_client_authority_cannot_supply_primary_evidence(self):
        for index, (detail, unit, reason) in enumerate((
            ('at the synthetic round tables', 'nos', 'contradiction'),
            ('Synthetic round tables with synthetic cafe chairs', 'nos', 'contradiction'),
            ('Synthetic cafe chairs and synthetic round tables', 'nos', 'contradiction'),
            ('No synthetic cafe chairs at the synthetic round tables', 'nos', 'contradiction'),
            ('Synthetic cafe chairs at the synthetic round tables', 'lot', 'unit_review_required'),
        )):
            with self.subTest(detail=detail, unit=unit):
                payload, item = self.selection_payload(detail, unit)
                row = payload['line_items'][0]
                row['pricing_authority'] = webapp.build_pricing_authority('catalog', row, price=999999,
                    reference_authority=webapp.exact_pricing_reference_authority(payload), catalog_item=item)
                _, result = self.fixture._owner_server_selection(payload, item, f'quote-spatial-negative-{index}')
                self.assertEqual(result['selections'][0]['reason'], reason)
                self.assertIsNone(self.fixture._ledger_price(result['line_items'], 'selected-row'))

    def test_a_duplicates_rows_come_back_as_sent_when_one_is_priced(self):
        # Duplicate Quote (#445): the request that prices a copy returns every row it sent, in its order, though a new
        # quote's rows are otherwise rebuilt from Quote Basis. Only the line the server granted gets a price, and the
        # name and reference of the catalogue item it is for; the others come back in the words sent.
        payload, item = self.selection_payload('Synthetic cafe chairs at the synthetic round tables')
        ticked = payload['line_items'][0]
        reworded = {'section': item['section'], 'description': 'White chairs by the counter', 'quantity': 5, 'unit': 'sets',
                    'pricing_keyword': item['id'], 'source_basis_line_id': 'reworded-row'}
        custom = {'section': item['section'], 'description': 'Lounge surround, oak', 'quantity': 2, 'unit': 'nos',
                  'pricing_keyword': '', 'source_basis_line_id': 'custom-row'}
        for row in (reworded, custom):
            row['pricing_authority'] = webapp.build_pricing_authority('historical', row)
        payload['line_items'] = [reworded, ticked, custom]
        lines = payload['quote_basis_sections'][0]['lines']
        lines.append({**lines[0], 'id': 'reworded-row'})
        lines.append({'id': 'custom-row', 'tag': 'Custom', 'custom_pricing': True, 'custom_confirmed': True, 'text': 'Lounge surround panel', 'quantity': 2, 'unit': 'nos'})
        payload['quote_basis'] = webapp.quote_basis_from_sections(payload['quote_basis_sections'])
        fields = ('source_basis_line_id', 'section', 'description', 'quantity', 'unit', 'pricing_keyword')
        sent = [tuple(row[field] for field in fields) for row in payload['line_items']]
        answers = {}
        for keep in (False, True):
            request = {**copy.deepcopy(payload), **({'keep_rows_as_sent': True} if keep else {})}
            _, answers[keep] = self.fixture._owner_server_selection(request, item, f'quote-copied-rows-{int(keep)}')
            self.assertEqual([entry['status'] for entry in answers[keep]['selections']], ['selected'])
        rows = answers[True]['line_items']
        sent[1] = (*sent[1][:2], item['description'], *sent[1][3:5], item['id'])
        self.assertEqual([tuple(row[field] for field in fields) for row in rows], sent)
        self.assertEqual([self.fixture._ledger_price(rows, row['source_basis_line_id']) for row in rows], [None, 6.00, None])
        self.assertNotEqual([tuple(row[field] for field in fields) for row in answers[False]['line_items']], sent)

    def copied_offer_request(self):
        """A saved quote with a line to price later, and the request its Duplicate sends."""
        payload, _ = self.fixture._owner_possible_match_payload(False, 'Synthetic kinetic sculpture')
        payload['quote_session'] = {'session_id': 'quote-copied-source'}
        row = payload['line_items'][0]
        row.update(section='Special Effects', quantity=2, unit='nos')
        row['pricing_authority'] = webapp.build_pricing_authority('none', row)
        line = {'id': row['source_basis_line_id'], 'tag': 'Custom', 'text': row['description'],
                'custom_pricing': True, 'quantity': 2, 'unit': 'nos'}
        payload['quote_basis_sections'] = [{'id': 'special-effects', 'title': 'Special Effects', 'lines': [line]}]
        payload['quote_basis'] = webapp.quote_basis_from_sections(payload['quote_basis_sections'])
        [offered] = webapp.project_deferred_pricing(payload, [row], offer=True)
        token = offered['unmatched_pricing_offer']
        webapp.LocalSqagStorage().create_or_update_quote_session(payload)
        copied = copy.deepcopy(payload)
        copied['quote_session'] = {'session_id': 'quote-copied-copy'}
        copied['copied_pricing_offers'] = {
            'session_id': 'quote-copied-source', 'quote_basis_sections': copy.deepcopy(payload['quote_basis_sections']),
            'line_items': [copy.deepcopy(offered)],
        }
        return copied, token

    def test_copied_quote_gets_its_own_price_later_offer_only_for_a_proven_source_receipt(self):
        # Duplicate Quote (#445): an offer is signed for its own quote, so the copy gets one signed for itself.
        copied, token = self.copied_offer_request()
        offers = webapp.copied_pricing_offers(copied)
        self.assertEqual(list(offers), [token])
        own = offers[token]
        self.assertRegex(own, r'^[a-f0-9]{64}$')
        self.assertNotEqual(own, token)
        # The copy's offer holds in the copy and nowhere else; the source's still does not hold in the copy.
        confirmed = copy.deepcopy(copied)
        confirmed['quote_basis_sections'][0]['lines'][0]['custom_confirmed'] = True
        confirmed['quote_basis'] = webapp.quote_basis_from_sections(confirmed['quote_basis_sections'])
        for session_id, receipt, holds in (('quote-copied-copy', own, True), ('quote-copied-copy', token, False),
                                           ('quote-copied-source', own, False), ('quote-copied-source', token, True)):
            confirmed['quote_session']['session_id'] = session_id
            confirmed['line_items'][0]['deferred_pricing'] = receipt
            with self.subTest(session_id=session_id, holds=holds):
                [row] = webapp.normalize_line_items_for_final_brief(confirmed)
                self.assertEqual(row.get('deferred_pricing'), receipt if holds else None)
                self.assertNotIn('approved_quote_amount', row)
        # A line already left for later is proven by the receipt it took up.
        taken_up = copy.deepcopy(copied)
        evidence = taken_up['copied_pricing_offers']['line_items'][0]
        evidence['deferred_pricing'] = evidence.pop('unmatched_pricing_offer')
        self.assertEqual(webapp.copied_pricing_offers(taken_up), offers)
        # The open size card holds receipts of its own (#385 row 40), each proven by the card's own lines.
        carded = copy.deepcopy(copied)
        analysed = carded['copied_pricing_offers']
        carded['copied_pricing_offers'] = {'session_id': analysed.pop('session_id'), 'quote_basis_sections': [], 'line_items': [], 'size_card': analysed}
        self.assertEqual(webapp.copied_pricing_offers(carded), offers)
        for field, value in (('unmatched_pricing_offer', '0' * 64), ('quantity', 3)):
            changed = copy.deepcopy(carded)
            changed['copied_pricing_offers']['size_card']['line_items'][0][field] = value
            with self.subTest(size_card=field):
                self.assertFalse(webapp.copied_pricing_offers(changed))

    def test_copied_quote_gets_no_offer_for_a_receipt_its_source_does_not_hold(self):
        copied, token = self.copied_offer_request()
        self.assertTrue(webapp.copied_pricing_offers(copied))

        def evidence(request):
            return request['copied_pricing_offers']['line_items'][0]

        def changed_words(request):
            evidence(request)['description'] = 'Synthetic kinetic mobile'
            evidence(request)['pricing_authority'] = webapp.build_pricing_authority('none', evidence(request))
            request['copied_pricing_offers']['quote_basis_sections'][0]['lines'][0]['text'] = 'Synthetic kinetic mobile'

        def changed_quantity(request):
            evidence(request)['quantity'] = 3
            evidence(request)['pricing_authority'] = webapp.build_pricing_authority('none', evidence(request))
            request['copied_pricing_offers']['quote_basis_sections'][0]['lines'][0]['quantity'] = 3

        def another_quote(request):
            other = copy.deepcopy(copied)
            other.pop('copied_pricing_offers')
            other['quote_session'] = {'session_id': 'quote-copied-other'}
            webapp.LocalSqagStorage().create_or_update_quote_session(other)
            request['copied_pricing_offers']['session_id'] = 'quote-copied-other'

        refused = {
            'forged': lambda request: evidence(request).update(unmatched_pricing_offer='0' * 64),
            'no receipt': lambda request: evidence(request).pop('unmatched_pricing_offer'),
            'changed words': changed_words,
            'changed quantity': changed_quantity,
            'priced row': lambda request: evidence(request).update(unit_price_override=5),
            'signed for another quote': another_quote,
            'a quote that does not exist': lambda request: request['copied_pricing_offers'].update(session_id='quote-copied-missing'),
            'the copy naming itself': lambda request: request['copied_pricing_offers'].update(session_id='quote-copied-copy'),
            'no source': lambda request: request['copied_pricing_offers'].pop('session_id'),
            'rows that are no rows': lambda request: request['copied_pricing_offers'].update(line_items=['x', None, 3]),
            'no request': lambda request: request.pop('copied_pricing_offers'),
        }
        for name, change in refused.items():
            request = copy.deepcopy(copied)
            change(request)
            with self.subTest(name):
                self.assertEqual(webapp.copied_pricing_offers(request), {})
        # A deleted source proves nothing, though its receipt was genuine until then.
        self.assertTrue(webapp.copied_pricing_offers(copied))
        self.assertTrue(webapp.LocalSqagStorage().delete_quote_session('quote-copied-source'))
        self.assertEqual(webapp.copied_pricing_offers(copied), {})

    def test_a_price_later_line_stays_one_when_its_pricing_reference_changes(self):
        # #209: a changed reference asks for a new Confirm, and that Confirm asked for a price for a line staff had left
        # to be priced later. The analysis' own receipt still proves the offer; each check is made on the new reference.
        copied, token = self.copied_offer_request()
        payload = {key: value for key, value in copied.items() if key != 'copied_pricing_offers'}
        reference = webapp.exact_pricing_reference_authority(payload)
        [row] = payload['line_items']
        payload['quote_basis_sections'][0]['lines'][0]['custom_confirmed'] = True
        row['deferred_pricing'] = token
        payload['quote_session'] = {'session_id': 'quote-copied-source', 'draft_state': {'originalAnalysisSnapshot': {
            'line_items': [{**row, 'unmatched_pricing_offer': token}],
            'pricing_analysis_seal': {'reference': {'digest': webapp.pricing_reference_catalog_digest(reference['detail'])}},
        }}}

        def changed(currency, *extra):
            detail = copy.deepcopy(reference['detail'])
            detail['currency'] = currency
            detail['items'] = [*detail['items'], *extra]
            return lambda *_args, **_kwargs: detail

        def later(request, reader):
            [answer] = webapp.project_deferred_pricing(request, request['line_items'], reference_reader=reader)
            return answer.get('deferred_pricing')

        first = later(payload, changed('USD'))
        self.assertRegex(first or '', r'^[a-f0-9]{64}$')
        self.assertNotEqual(first, token)
        # Confirmed since then, the row holds the newer receipt: it stands, and so it does after another change.
        payload['line_items'][0]['deferred_pricing'] = first
        self.assertEqual(later(payload, changed('USD')), first)
        self.assertRegex(later(payload, changed('EUR')) or '', r'^[a-f0-9]{64}$')

        listed = {'id': 'late-sculpture', 'section': row['section'], 'description': row['description'], 'unit_hint': 'nos', 'sale_unit_price': 80}
        self.assertIsNone(later(payload, changed('USD', listed)), 'an item the changed reference lists is asked for its price')
        payload['line_items'][0]['deferred_pricing'] = token

        def snapshot(request):
            return request['quote_session']['draft_state']['originalAnalysisSnapshot']

        def edited(both, shown):
            """The line and its row read otherwise, as a page would send them; the receipts are the genuine ones."""
            def change(request):
                line, sent = request['quote_basis_sections'][0]['lines'][0], request['line_items'][0]
                line.update(shown)
                sent.update(both)
                sent['pricing_authority'] = webapp.build_pricing_authority('none', sent)
            return change

        def another_line(request):
            edited({'source_basis_line_id': 'another-line'}, {'id': 'another-line'})(request)
            snapshot(request)['line_items'][0]['source_basis_line_id'] = 'another-line'

        def another_section(request):
            edited({'section': 'Structures'}, {})(request)
            request['quote_basis_sections'][0]['title'] = 'Structures'

        def forged(request):
            request['line_items'][0].update(deferred_pricing='0' * 64)
            snapshot(request)['line_items'][0].update(unmatched_pricing_offer='0' * 64, deferred_pricing='0' * 64)

        def claims_the_new_list(request):
            snapshot(request)['pricing_analysis_seal']['reference'].update(
                digest=webapp.pricing_reference_catalog_digest(changed('USD')()))

        def claims_another_size(request):
            edited({'quantity': 3}, {'quantity': 3})(request)
            snapshot(request)['line_items'][0]['quantity'] = 3

        def claims_other_words(request):
            edited({'description': 'Synthetic kinetic mobile'}, {'text': 'Synthetic kinetic mobile'})(request)
            snapshot(request)['line_items'][0]['description'] = 'Synthetic kinetic mobile'

        def another_reference(request):
            request['pricing_reference'] = {'id': 'another-reference', 'source': reference['source']}
            if 'pricing_reference_id' in request:
                request['pricing_reference_id'] = 'another-reference'

        def renamed(*_args, **_kwargs):
            return {**changed('USD')(), 'id': 'another-reference'}

        # #334 row 72: Confirm gives the row the section's title as the changed reference has it. Capitals alone are no other section.
        for title, stands in ((row['section'].upper(), True), (row['section'] + '.', False)):
            request = copy.deepcopy(payload)
            edited({'section': title}, {})(request)
            with self.subTest(section=title):
                self.assertEqual(bool(later(request, changed('USD'))), stands)

        # Each of these passes every check of a new offer: only the receipt says no.
        unproven = {
            'both receipts forged': forged,
            'a forged digest': lambda request: snapshot(request)['pricing_analysis_seal']['reference'].update(digest='sha256:' + '1' * 64),
            'an analysis that claims the changed list': claims_the_new_list,
            'no analysis': lambda request: request['quote_session']['draft_state'].pop('originalAnalysisSnapshot'),
            'a digest that is no digest': lambda request: snapshot(request)['pricing_analysis_seal']['reference'].update(digest=['sha256:' + '1' * 64]),
            'rows that are no rows': lambda request: (request['line_items'][0].update(deferred_pricing='0' * 64), snapshot(request).update(line_items=['x', None, 3])),
            'another quote': lambda request: request['quote_session'].update(session_id='quote-copied-other'),
            'another line': another_line,
            'other words': edited({'description': 'Synthetic kinetic mobile'}, {'text': 'Synthetic kinetic mobile'}),
            'other words at another size': edited({'description': 'Synthetic kinetic mobile', 'quantity': 3}, {'text': 'Synthetic kinetic mobile', 'quantity': 3}),
            'a size the analysis is said to have had': claims_another_size,
            'other words the analysis is said to have had': claims_other_words,
            'another section': another_section,
            'another pricing reference': another_reference,
        }
        for name, change in unproven.items():
            request = copy.deepcopy(payload)
            change(request)
            reader = renamed if change is another_reference else changed('USD')
            with self.subTest(name):
                [offered] = webapp.project_deferred_pricing(request, request['line_items'], offer=True, reference_reader=reader)
                self.assertRegex(offered.get('unmatched_pricing_offer') or '', r'^[a-f0-9]{64}$')
                self.assertIsNone(later(request, reader))
        with self.subTest('another user'):
            [answer] = webapp.project_deferred_pricing(payload, payload['line_items'], reference_reader=changed('USD'), storage_scope='another-user')
            self.assertIsNone(answer.get('deferred_pricing'))
        for name, change in {
            'a row staff did not leave for later': lambda request: request['line_items'][0].pop('deferred_pricing'),
            'a line staff excluded': lambda request: request['quote_basis_sections'][0]['lines'][0].update(tag='Exclude'),
            'a row with a price': lambda request: request['line_items'][0].update(unit_price_override=5),
        }.items():
            request = copy.deepcopy(payload)
            change(request)
            with self.subTest(name):
                self.assertIsNone(later(request, changed('USD')))

    def test_a_price_later_line_stays_one_at_the_size_staff_type_only_where_the_analysis_offered_it(self):
        # #209 row 59, the table "A line left to price later at a typed size" in docs/ARCHITECTURE.md. The page sends every
        # part of this request, so all of it is untrusted but the receipts this server signed.
        self.maxDiff = None
        words, counted = 'Synthetic kinetic sculpture', '6 nos synthetic bar stool'
        sizes = {'the analysis size': {}, 'a quantity': {'quantity': 3}, 'a unit': {'unit': 'sets'}, 'both': {'quantity': 3, 'unit': 'sets'}}

        def request_for(text, typed_line, typed_row, *, line_words=None, row_words=None):
            """A quote offered `text` at 2 nos, its line and its row then changed by staff, and the reference it uses."""
            copied, _ = self.copied_offer_request()
            payload = {key: value for key, value in copied.items() if key != 'copied_pricing_offers'}
            [row], [line] = payload['line_items'], payload['quote_basis_sections'][0]['lines']
            row.pop('unmatched_pricing_offer', None)
            row.update(description=text, quantity=2, unit='nos')
            line.update(text=text, quantity=2, unit='nos')
            row['pricing_authority'] = webapp.build_pricing_authority('none', row)
            payload['quote_session'] = {'session_id': 'quote-copied-source'}
            [offered] = webapp.project_deferred_pricing(payload, payload['line_items'], offer=True)
            detail = webapp.exact_pricing_reference_authority(payload)['detail']
            payload['quote_session']['draft_state'] = {'originalAnalysisSnapshot': {
                'line_items': [copy.deepcopy(offered)], 'pricing_analysis_seal': {'reference': {'digest': webapp.pricing_reference_catalog_digest(detail)}}}}
            line.update(custom_confirmed=True, text=line_words or text, **typed_line)
            row.update(deferred_pricing=offered['unmatched_pricing_offer'], description=row_words or text, **typed_row)
            row['pricing_authority'] = webapp.build_pricing_authority('none', row)
            return payload, detail

        def answer(payload, detail, *extra, **options):
            listed = {**detail, 'items': [*detail['items'], *extra]}
            [row] = webapp.project_deferred_pricing(payload, payload['line_items'], reference_reader=lambda *_args, **_kwargs: listed, **options)
            return row.get('deferred_pricing') or ''

        granted, analysed = r'^[a-f0-9]{64}$', lambda payload: payload['quote_session']['draft_state']['originalAnalysisSnapshot']['line_items'][0]
        for line_size, on_line in sizes.items():
            for row_size, on_row in sizes.items():
                payload, detail = request_for(words, on_line, on_row)
                with self.subTest(line=line_size, row=row_size):
                    receipt = answer(payload, detail)
                    self.assertRegex(receipt, granted)
                    # The new receipt is for this size: it holds without the analysis, at this size and at no other.
                    kept = copy.deepcopy(payload)
                    kept['line_items'][0]['deferred_pricing'] = receipt
                    kept['quote_session'].pop('draft_state')
                    self.assertEqual(answer(kept, detail), receipt)
                    kept['line_items'][0]['quantity'] = kept['quote_basis_sections'][0]['lines'][0]['quantity'] = 11
                    self.assertEqual(answer(kept, detail), '')
                    # A quote with no analysis kept: the receipt for its line's size proves the size typed in Output.
                    unkept = copy.deepcopy(payload)
                    unkept['line_items'][0]['deferred_pricing'] = answer(*request_for(words, on_line, on_line))
                    unkept['quote_session'].pop('draft_state')
                    self.assertRegex(answer(unkept, detail), granted)
                    # The row lost its receipt in an earlier release: the page asks with any, and the analysis' one proves it.
                    payload['line_items'][0]['deferred_pricing'] = '0' * 64
                    self.assertRegex(answer(payload, detail), granted)
                    # Never offered, or offered to someone else: whatever the page sends, there is none.
                    self.assertEqual(answer(payload, detail, storage_scope='another-user'), '')
                    unit = payload['line_items'][0]['unit']
                    listed = {'id': 'late-sculpture', 'section': payload['line_items'][0]['section'], 'description': words, 'unit_hint': unit, 'sale_unit_price': 80}
                    self.assertEqual(answer(payload, detail, listed), '', 'the list has the item in the unit the row has now')
                    for forged in ({'unmatched_pricing_offer': '0' * 64, 'deferred_pricing': ''}, {'unmatched_pricing_offer': None, 'deferred_pricing': None}):
                        never = copy.deepcopy(payload)
                        analysed(never).update(forged)
                        self.assertEqual(answer(never, detail), '')
                    # An offer is only ever made at the line's own size.
                    [offered] = webapp.project_deferred_pricing(payload, payload['line_items'], offer=True)
                    self.assertEqual(bool(offered.get('unmatched_pricing_offer')), {'quantity': 2, 'unit': 'nos', **on_line} == {'quantity': 2, 'unit': 'nos', **on_row})
        # A size the words begin with leaves them once staff type it, in the line, the row or both.
        bare = 'synthetic bar stool'
        for typed, line_words, row_words, holds in (
            ({'quantity': 6}, counted, counted, True), ({'quantity': 6}, counted, bare, True), ({'quantity': 6}, bare, counted, True),
            ({'quantity': 6}, bare, bare, True), ({'quantity': 7}, bare, bare, True), ({'quantity': 7}, counted, counted, True),
            ({'quantity': 7}, counted, bare, True), ({'quantity': 7}, bare, counted, True), ({'unit': 'sets'}, counted, bare, True),
            ({'quantity': 7}, counted, '7 nos synthetic bar stool', False), ({'quantity': 7}, '7 nos synthetic bar stool', '7 nos synthetic bar stool', False),
            ({'quantity': 6}, 'synthetic bar table', 'synthetic bar table', False),
        ):
            with self.subTest(typed=typed, line=line_words, row=row_words):
                self.assertEqual(bool(answer(*request_for(counted, typed, typed, line_words=line_words, row_words=row_words))), holds)
        # No size at all is nothing to price later.
        for typed in ({'quantity': 0}, {'quantity': ''}, {'quantity': -1}, {'unit': ''}):
            for where in ((typed, typed), ({}, typed), (typed, {})):
                with self.subTest(no_size=where):
                    self.assertEqual(answer(*request_for(words, *where)), '')

    def test_a_copy_made_after_its_reference_changed_gets_an_offer_only_for_a_proven_receipt(self):
        # #209: the source's receipt is signed for the list its analysis had. A copy sends that analysis with its request.
        copied, token = self.copied_offer_request()
        analysed = webapp.pricing_reference_catalog_digest(webapp.exact_pricing_reference_authority(copied)['detail'])
        evidence = copied['copied_pricing_offers']['line_items'][0]
        copied['quote_session']['draft_state'] = {'originalAnalysisSnapshot': {
            'line_items': [copy.deepcopy(evidence)], 'pricing_reference': {'digest': analysed}}}
        exact = webapp.exact_pricing_reference_authority

        def changed(*args, **kwargs):
            reference = copy.deepcopy(exact(*args, **kwargs))
            reference['detail']['currency'] = 'EUR'
            return reference

        def snapshot(request):
            return request['quote_session']['draft_state']['originalAnalysisSnapshot']

        with mock.patch.object(webapp, 'exact_pricing_reference_authority', changed):
            [(source, own)] = webapp.copied_pricing_offers(copied).items()
            self.assertEqual(source, token)
            self.assertNotIn(own, ('', token))
            for name, change in {
                'forged': lambda request: (request['copied_pricing_offers']['line_items'][0].update(unmatched_pricing_offer='0' * 64),
                                           snapshot(request)['line_items'][0].update(unmatched_pricing_offer='0' * 64)),
                'a forged digest': lambda request: snapshot(request)['pricing_reference'].update(digest='sha256:' + '1' * 64),
                'no analysis': lambda request: request['quote_session'].pop('draft_state'),
                'a quote that does not exist': lambda request: request['copied_pricing_offers'].update(session_id='quote-copied-missing'),
            }.items():
                request = copy.deepcopy(copied)
                change(request)
                with self.subTest(name):
                    self.assertEqual(webapp.copied_pricing_offers(request), {})

    def test_only_a_duplicates_request_is_answered_with_price_later_offers(self):
        copied, token = self.copied_offer_request()
        self.assertIsNone(webapp.price_line_items(copied).copied_offers)
        self.assertEqual(list(webapp.price_line_items(copied, keep_rows=True).copied_offers), [token])

    def test_deferred_pricing_binds_scope_measurements_session_and_current_catalogue(self):
        payload, _ = self.fixture._owner_possible_match_payload(False, 'Synthetic kinetic sculpture')
        payload['quote_session'] = {'session_id': 'quote-deferred-synthetic'}
        row = payload['line_items'][0]
        row.update(section='Special Effects', quantity=2, unit='nos')
        row['pricing_authority'] = webapp.build_pricing_authority('none', row)
        line = {'id': row['source_basis_line_id'], 'tag': 'Custom', 'text': row['description'],
                'custom_pricing': True, 'quantity': 2, 'unit': 'nos'}
        payload['quote_basis_sections'] = [{'id': 'special-effects', 'title': 'Special Effects', 'lines': [line]}]
        payload['quote_basis'] = webapp.quote_basis_from_sections(payload['quote_basis_sections'])
        [offered] = webapp.project_deferred_pricing(
            payload, [row], offer=True, source_measurements={row['source_basis_line_id']: [2, 'nos']},
        )
        self.assertNotIn('unmatched_pricing_offer', webapp.project_deferred_pricing(
            payload, [row], offer=True, source_measurements={row['source_basis_line_id']: [2, 'sets']},
        )[0])
        token = offered['unmatched_pricing_offer']
        self.assertNotIn('deferred_pricing', webapp.normalize_line_items_for_final_brief(payload)[0])
        line['custom_confirmed'] = True
        row['deferred_pricing'] = token
        payload['quote_basis'] = webapp.quote_basis_from_sections(payload['quote_basis_sections'])
        for normalizer in (webapp.normalize_line_items_for_quote_basis_review, webapp.normalize_line_items_for_final_brief):
            [normalised] = normalizer(payload)
            self.assertEqual(normalised['deferred_pricing'], token)
            self.assertEqual(normalised['pricing_authority']['variant'], 'none')
            self.assertNotIn('approved_quote_amount', normalised)
        diagnostic_row = {**normalised, 'diagnostic_row_id': 'row-0'}
        diagnostic = {'source_basis_line_id': row['source_basis_line_id'], 'diagnostic_row_id': 'row-0',
                      'status': 'deferred-pricing'}
        self.assertEqual(webapp.generation_output_rows([diagnostic_row], [diagnostic])['rows'][0]['deferred_pricing'], token)
        with self.assertRaisesRegex(ValueError, 'contradicts the admitted pricing deferral'):
            webapp.generation_output_rows([diagnostic_row], [{**diagnostic, 'status': 'unmatched'}])

        reference = webapp.exact_pricing_reference_authority(payload)
        old_binding = [payload['quote_session']['session_id'], reference['source'], reference['id'],
                       webapp.pricing_reference_catalog_digest(reference['detail']), webapp.pricing_authority_context(row), 2.0]
        old_digest = hashlib.sha256(json.dumps(old_binding, sort_keys=True, ensure_ascii=True).encode('utf-8')).hexdigest()
        for field, value in (('deferred_pricing', None), ('deferred_pricing', '0' * 64),
                             ('deferred_pricing', old_digest), ('quantity', 3),
                             ('description', 'Synthetic kinetic mobile'), ('unit', 'sets'),
                             ('source_basis_line_id', 'edited-synthetic'), ('section', 'Structures'),
                             ('unit_price_override', 0), ('pricing_authority', 'none')):
            bad = copy.deepcopy(payload)
            bad['line_items'][0][field] = value
            edited_row = bad['line_items'][0]
            edited_line = bad['quote_basis_sections'][0]['lines'][0]
            if field in ('quantity', 'description', 'unit', 'source_basis_line_id', 'section'):
                edited_row['pricing_authority'] = webapp.build_pricing_authority('none', edited_row)
                if field == 'section':
                    bad['quote_basis_sections'][0]['title'] = value
                else:
                    edited_line[{'description': 'text', 'source_basis_line_id': 'id'}.get(field, field)] = value
                bad['quote_basis'] = webapp.quote_basis_from_sections(bad['quote_basis_sections'])
            with self.subTest(field=field, value=value):
                [rejected] = webapp.normalize_line_items_for_final_brief(bad)
                self.assertNotIn('deferred_pricing', rejected)
                if field not in ('unit_price_override', 'pricing_authority'):
                    self.assertEqual(rejected['pricing_authority']['variant'], 'none')
        copied = copy.deepcopy(payload)
        copied['quote_session']['session_id'] = 'quote-other-synthetic'
        self.assertNotIn('deferred_pricing', webapp.normalize_line_items_for_final_brief(copied)[0])
        aliased = copy.deepcopy(payload)
        alias = aliased['quote_basis_sections'][0]['lines'][0]
        alias.update(id='basis-synthetic', source_line_item_id=row['source_basis_line_id'])
        [alias_offer] = webapp.project_deferred_pricing(aliased, aliased['line_items'], offer=True)
        aliased['line_items'][0]['deferred_pricing'] = alias_offer['unmatched_pricing_offer']
        self.assertIn('deferred_pricing', webapp.project_deferred_pricing(aliased, aliased['line_items'])[0])
        alias['id'] = 'changed-basis-synthetic'
        self.assertNotIn('deferred_pricing', webapp.project_deferred_pricing(aliased, aliased['line_items'])[0])
        excluded = copy.deepcopy(payload)
        excluded['quote_basis_sections'][0]['lines'][0]['tag'] = 'Exclude'
        excluded['quote_basis'] = webapp.quote_basis_from_sections(excluded['quote_basis_sections'])
        self.assertNotIn('deferred_pricing', webapp.normalize_line_items_for_final_brief(excluded)[0])
        selection = webapp.explicit_pricing_reference_selection(payload)
        late_catalogue = {
            'id': selection['id'], 'source': selection['source'], 'currency': 'SGD',
            'items': [{'id': f'test-{index}', 'section': 'Structures', 'description': f'Fixture beam {index}',
                       'unit_hint': 'nos', 'sale_unit_price': 10} for index in range(499)]
            + [{'id': 'late-sculpture', 'section': row['section'], 'description': row['description'],
                'unit_hint': 'nos', 'sale_unit_price': 80}],
        }
        # Row 500 now reaches the prompt too (#446: no row limit), and the server still finds it, so no offer is made.
        self.assertTrue(any(entry['id'] == 'late-sculpture' for entry in webapp.pricing_catalog_prompt_rows_from_reference(late_catalogue)))
        reader = lambda *_args, **_kwargs: late_catalogue
        self.assertNotIn('unmatched_pricing_offer', webapp.project_deferred_pricing(payload, [row], offer=True, reference_reader=reader)[0])
        self.assertNotIn('deferred_pricing', webapp.project_deferred_pricing(payload, [row], reference_reader=reader)[0])
        changed_catalogue = copy.deepcopy(reference['detail'])
        changed_catalogue['currency'] = 'USD'
        self.assertNotEqual(webapp.pricing_reference_catalog_digest(changed_catalogue), old_binding[3])
        changed_reader = lambda *_args, **_kwargs: changed_catalogue
        self.assertNotIn('deferred_pricing', webapp.project_deferred_pricing(payload, [row], reference_reader=changed_reader)[0])
        self.assertIn('unmatched_pricing_offer', webapp.project_deferred_pricing(
            payload, [row], offer=True, reference_reader=changed_reader,
        )[0])
        other_reference = copy.deepcopy(payload)
        other_reference['pricing_reference_id'] = 'other-synthetic-reference'
        other_reference['pricing_reference']['id'] = 'other-synthetic-reference'
        same_catalogue = {**reference['detail'], 'id': 'other-synthetic-reference'}
        same_catalogue_reader = lambda *_args, **_kwargs: same_catalogue
        self.assertIn('unmatched_pricing_offer', webapp.project_deferred_pricing(
            other_reference, [row], offer=True, reference_reader=same_catalogue_reader,
        )[0])
        self.assertNotIn('deferred_pricing', webapp.project_deferred_pricing(
            other_reference, [row], reference_reader=same_catalogue_reader,
        )[0])

        self.fixture._ledger_sync(payload)
        storage = webapp.LocalSqagStorage()
        storage.create_or_update_quote_session(payload)
        reopened = webapp.read_quote_session_metadata(payload['quote_session']['session_id'])
        payload['quote_session']['draft_state'] = reopened['draft_state']
        self.assertEqual(webapp.normalize_line_items_for_final_brief(payload)[0]['deferred_pricing'], token)

        priced = {**row, 'source_basis_line_id': 'manual-synthetic', 'description': 'Manual item',
                  'quantity': 1, 'unit_price_override': 50}
        priced.pop('deferred_pricing')
        priced['pricing_authority'] = webapp.build_pricing_authority(
            'manual', priced, price=50, reference_authority=webapp.exact_pricing_reference_authority(payload))
        draft_state = payload['quote_session']['draft_state']
        draft_state['outputRows'] = [row, priced]
        self.assertEqual(webapp.quote_session_commercials(payload, {})['subtotal'], 50)
        self.assertIn('deferred_pricing', webapp.payload_to_brief(payload)['line_items'][0])
        storage.create_or_update_quote_session(payload)
        self.assertEqual(webapp.read_quote_session_metadata(payload['quote_session']['session_id'])['commercials']['grand_total'], 54.5)
        for invalid in (None, '0' * 64, old_digest):
            draft_state['outputRows'][0] = {**row, 'deferred_pricing': invalid}
            storage.create_or_update_quote_session(payload)
            saved = webapp.read_quote_session_metadata(payload['quote_session']['session_id'])['commercials']
            self.assertEqual([saved[key] for key in ('subtotal', 'tax_amount', 'grand_total')], [None, None, None])
            with self.assertRaises(webapp.QuoteCommercialStateError):
                webapp.payload_to_brief(payload)

        def actor(workspace, subject):
            return {'auth_mode': webapp.INTERNAL_AUTH_MODE, 'user': {'account': workspace, 'subject': subject}}

        owner = actor('workspace-synthetic', 'user-synthetic')
        reference_reader = lambda *_args, **_kwargs: reference['detail']
        with mock.patch.object(webapp, 'configured_storage_mode', return_value='database'):
            [scoped] = webapp.project_deferred_pricing(payload, [row], owner, offer=True, reference_reader=reference_reader)
            self.assertNotEqual(scoped['unmatched_pricing_offer'], token)
            scoped_row = {**row, 'deferred_pricing': scoped['unmatched_pricing_offer']}
            payload['line_items'] = [scoped_row]
            draft_state['outputRows'][0] = scoped_row
            for auth, allowed in ((owner, True), (actor('other-workspace', 'user-synthetic'), False),
                                  (actor('workspace-synthetic', 'other-user'), False)):
                with self.subTest(auth=auth):
                    [validated] = webapp.project_deferred_pricing(payload, [scoped_row], auth, reference_reader=reference_reader)
                    self.assertEqual('deferred_pricing' in validated, allowed)
                    saved = webapp.quote_session_commercials(
                        payload, {}, reference_reader=reference_reader, storage_scope=webapp.pricing_ledger_scope_for_auth_session(auth),
                    )
                    self.assertEqual(saved['subtotal'], 50 if allowed else None)
            with mock.patch.object(webapp, 'pricing_analysis_seal_key', return_value=None):
                self.assertNotIn('deferred_pricing', webapp.project_deferred_pricing(
                    payload, [scoped_row], owner, reference_reader=reference_reader,
                )[0])
                self.assertNotIn('unmatched_pricing_offer', webapp.project_deferred_pricing(
                    payload, [row], owner, offer=True, reference_reader=reference_reader,
                )[0])


if __name__ == '__main__':
    unittest.main()
