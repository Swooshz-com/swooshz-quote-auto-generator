"""A running analysis survives a bad status answer or a lost answer to its start, with one job start and one AI call, a
resumed analysis is checked like a normal one, and a kept analysis is used only for the files and details it was started
with (#209).
Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'badStatusAnswerAskedAgain:serverError500',
    'badStatusAnswerAskedAgain:gateway502',
    'badStatusAnswerAskedAgain:unavailable503',
    'badStatusAnswerAskedAgain:proxyPage200',
    'badStatusAnswerAskedAgain:cutShortJson',
    'badStatusAnswerAskedAgain:emptyObject',
    'badStatusAnswerAskedAgain:proxyNotFound',
    'limitReachedKeepsTheJob:reAnalyse',
    'limitReachedKeepsTheJob:refresh',
    'lostStartAnswerFindsTheJob:connectionLost',
    'lostStartAnswerFindsTheJob:gateway502',
    'lostStartAnswerFindsTheJob:proxyPage200',
    'lostStartAnswerJobNotKnownYet',
    'lostStartAnswerAndNoStatusKeepsTheJob',
    'keptJobInputsChanged:imageReplacedThenNext',
    'keptJobInputsChanged:imageAddedThenReAnalyse',
    'keptJobInputsChanged:imageAddedThenRefresh',
    'keptJobInputsChanged:knownDetailsThenReAnalyse',
    'keptJobInputsChanged:clarificationAnswer',
    'keptJobUnchanged:clarificationAnswer',
    'keptJobUnchanged:reAnalyseOnAQuote',
    'keptJobUnchanged:next',
    'resultChecked:kept:noRefresh',
    'resultChecked:kept:afterRefresh',
    'resultChecked:otherRun:noRefresh',
    'resultChecked:otherRun:afterRefresh',
    'resultChecked:changedReference:noRefresh',
    'resultChecked:changedReference:afterRefresh',
    'resultChecked:noItems:noRefresh',
    'resultChecked:noItems:afterRefresh',
    'resultChecked:noBasis:noRefresh',
    'resultChecked:noBasis:afterRefresh',
    'resultChecked:questions:noRefresh',
    'resultChecked:questions:afterRefresh',
    'resultChecked:questionsOnly:noRefresh',
    'resultChecked:questionsOnly:afterRefresh',
    'questionsOnlySaysTheSameBothWays',
    'emptyResultLeavesTheQuote:noRefresh',
    'emptyResultLeavesTheQuote:afterRefresh',
)


class AnalysisRecoveryBrowserTest(unittest.TestCase):
    def test_an_analysis_is_kept_through_bad_answers_and_checked_the_same_after_a_refresh(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-analysis-recovery.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


class KeptAnalysisInputsTest(unittest.TestCase):
    """What the kept analysis is compared on: each input the analysis reads changes it, and nothing else (#209). The
    page walks above cover the inputs staff can change after the limit; mode and booth size are covered here."""

    def test_each_analysis_input_changes_the_signature(self):
        script = r"""
const fs = require("fs");
const assert = require("assert");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
function extractFunction(name) {
  const start = source.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`Missing function ${name}`);
  let depth = 0;
  for (let index = source.indexOf(") {", start) + 2; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    if (source[index] === "}" && --depth === 0) return source.slice(start, index + 1);
  }
  throw new Error(`Unclosed function ${name}`);
}
const ANALYSIS_MODE_STANDARD = "standard";
const ANALYSIS_MODE_HIGH_QUALITY = "high_quality";
const ANALYSIS_INPUTS_CHANGED_MESSAGE = source.match(/const ANALYSIS_INPUTS_CHANGED_MESSAGE = "([^"]+)";/)[1];
const state = {
  images: [{ fingerprint: "sha256:a" }], boothDimensions: { dimension_source: "default" }, knownDetailsSize: { decision: null },
  pendingFeedback: "", blockingClarificationQuestions: [], quoteBasisSections: [{ id: "s", lines: [{ id: "carpet" }] }],
  lineItems: [{ source_basis_line_id: "carpet", quantity: 36 }], outputRows: [], activeJob: null,
};
const elements = { knownDetails: { value: "Synthetic details" } };
let messages = [];
// Stand-ins for the page's own helpers: a file is told apart by its fingerprint, or not at all.
const referenceFilesDependencySignature = (images) => (images.every((image) => image.fingerprint) ? JSON.stringify(images.map((image) => image.fingerprint)) : "");
const quoteBasisPersistenceProjection = () => ({ quote_basis_sections: state.quoteBasisSections });
const outputRowsToLineItems = (rows) => rows;
const unreadDraftJob = () => state.activeJob;
const clearActiveJob = () => { state.activeJob = null; };
const renderMessages = (texts, tone, options) => { if (texts.length) messages.push([texts[0], tone, options.source]); };
eval(["normalizeAnalysisMode", "changeDigest", "analysisInputSignature", "keptDraftJobForPage", "dropChangedDraftJob"].map(extractFunction).join("\n"));

const base = analysisInputSignature("standard");
assert.match(base, /^[0-9a-f]{16}$/);
assert.strictEqual(analysisInputSignature("standard"), base);
const changes = {
  files: () => state.images.push({ fingerprint: "sha256:b" }),
  mode: () => "high_quality",
  knownDetails: () => { elements.knownDetails.value = "Booth 9m x 4m"; },
  boothSize: () => { state.boothDimensions = { dimension_source: "user", booth_width: 9, booth_depth: 4, booth_size: "9m x 4m" }; },
  sizeDecision: () => { state.knownDetailsSize = { decision: { booth_size: "9m x 4m", decision: "applied" } }; },
  answers: () => { state.blockingClarificationQuestions = [{ question: "Counter width?", answer: "3 metres" }]; },
  basis: () => { state.quoteBasisSections = [{ id: "s", lines: [{ id: "counter" }] }]; },
  items: () => { state.lineItems = [{ source_basis_line_id: "carpet", quantity: 40 }]; },
};
// A price the page works out again is not an analysis input.
state.lineItems = [{ ...state.lineItems[0], effective_unit_price: 14.4 }];
assert.strictEqual(analysisInputSignature("standard"), base);
state.lineItems = [{ source_basis_line_id: "carpet", quantity: 36 }];
// Nor is the note that sends the clarification answers: Re-Analyse reads the same answers without it.
state.pendingFeedback = "Use these clarification answers to generate the final Quote Basis.";
assert.strictEqual(analysisInputSignature("standard"), base);
state.pendingFeedback = "";
for (const [name, change] of Object.entries(changes)) {
  const saved = JSON.stringify({ state, knownDetails: elements.knownDetails.value });
  const mode = change() || "standard";
  assert.notStrictEqual(analysisInputSignature(mode), base, name);
  const restored = JSON.parse(saved);
  Object.assign(state, restored.state);
  elements.knownDetails.value = restored.knownDetails;
  assert.strictEqual(analysisInputSignature("standard"), base, `${name} restored`);
}
// A mode the page does not know is the standard one, as the analysis reads it.
assert.strictEqual(analysisInputSignature("unknown-mode"), base);

// A kept job is used while the page matches; its own mode stands when the caller asks none.
const kept = { id: "job-12345678", analysisMode: "high_quality", inputSignature: analysisInputSignature("high_quality") };
state.activeJob = kept;
assert.strictEqual(keptDraftJobForPage(), kept);
assert.strictEqual(keptDraftJobForPage("high_quality"), kept);
assert.deepStrictEqual(messages, []);
// Asked for another mode, or with a file the page cannot tell apart, or kept by a build without a signature: dropped.
for (const [name, prepare, mode] of [
  ["mode", () => {}, "standard"],
  ["weak file", () => { state.images = [{ fingerprint: "" }]; }, null],
  ["no signature", () => { state.activeJob = { id: "job-12345678", analysisMode: "standard" }; }, null],
]) {
  state.images = [{ fingerprint: "sha256:a" }];
  state.activeJob = { ...kept };
  messages = [];
  prepare();
  assert.strictEqual(keptDraftJobForPage(mode), null, name);
  assert.strictEqual(state.activeJob, null, name);
  assert.deepStrictEqual(messages, [[ANALYSIS_INPUTS_CHANGED_MESSAGE, "warn", "analysis_inputs"]], name);
}
"""
        completed = subprocess.run([fixtures.require_node(self), '-e', script], cwd=fixtures.ROOT, text=True,
                                   encoding='utf-8', capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)


if __name__ == '__main__':
    unittest.main()
