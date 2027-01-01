"""Two browsers on one quote (#209), in the real UI with the mock AI: the second browser's refused save is shown at
once on every path (Output price, step tab, Dashboard, an analysis finishing after the other browser saved), its work
stays on the page and can be saved as a new quote, and the first quote never changes. A reopened quote that nothing
changed is not saved again by its step tabs or Back to Dashboard, unless the page holds a file the server did not list
(#517). Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

# Runs the app's own save path on an opened quote: the page's files are argv[1], the server's list argv[2].
SERVER_LOAD_SCRIPT = r"""
const fs = require("fs");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
const take = (name) => {
  const start = source.search(new RegExp(`^(async )?function ${name}\\(`, "m"));
  if (start < 0) throw new Error(`Missing function ${name}`);
  return source.slice(start, source.indexOf("\n}\n", start) + 3);
};
const names = ["confirmServerLoadedQuoteSessionDraft", "rememberConfirmedQuoteSessionDraft", "quoteSessionDraftComparisonKey",
  "quoteCommercialReviewRequired", "onlyPricingReviewChangedDraft", "quoteSessionDraftIsConfirmed", "openBoxHoldsSave", "saveQuoteSessionDraftState"];
const classAt = source.indexOf("class DraftFileContents {");
const fileOwner = source.slice(classAt, source.indexOf("\n}\n", classAt) + 3);
const open = new Function("pageFiles", "sent", `
  let quoteSessionConfirmedDraftSessionId = "", quoteSessionConfirmedDraftKey = "";
  let quoteSessionDraftSavePromise = null, quoteSessionDraftSaveTimer = null;
  const state = { quoteSessionId: "quote-opened", pricingDraftVersion: "a".repeat(64), outputRows: [], images: pageFiles, headerLogo: null };
  // Every file here is loaded, so no list is held back (tests.test_tab_recovery_rows covers the others).
  const referenceFileHasPayload = () => true, referenceFileIsHere = () => true, isDesignReference = () => false;
  const safeQuoteSessionId = (value) => value, normalizedContentFingerprint = (value) => String(value || "");
  const currentQuoteSessionDraftState = () => ({ quoteDetails: { clientName: "Synthetic Customer" } });
  const sessionFileRecordsFromDraft = () => pageFiles;
  const commitActiveOutputEditor = () => "", quoteSessionDraftStateCanSave = () => true, saveSessionState = () => {};
  const ensureClientQuoteSessionId = () => state.quoteSessionId, refusedQuoteSave = { say() {} };
  const ownQuoteSaves = { unanswered: () => null, changeIsUnheard: () => false };
  const saveCurrentQuoteSession = async (options) => {
    sent.push(options.includeDraftFiles ? options.draftFiles.map((file) => file.name) : "no file list");
    return { session_id: state.quoteSessionId };
  };
  ${names.map(take).join("\n")}
  ${fileOwner}
  const draftFileContents = new DraftFileContents();
  const confirm = (id, files) => { draftFileContents.noteServerFiles(id, files); confirmServerLoadedQuoteSessionDraft(id); };
  return { confirm, save: saveQuoteSessionDraftState };`);
(async () => {
  const [pageFiles, serverFiles] = process.argv.slice(1).map((text) => JSON.parse(text));
  const sent = [];
  const quote = open(pageFiles, sent);
  quote.confirm("quote-opened", serverFiles);
  await quote.save();
  console.log(JSON.stringify(sent));
})();
"""


def draft_file(name, **extra):
    return {"session_file_key": f"key-{name}", "file_role": "reference", "name": name, "type": "image/png", "size": 64, **extra}


class ServerLoadedDraftFilesTest(unittest.TestCase):
    def test_a_quote_opened_with_other_files_than_the_server_listed_is_saved_with_its_files(self):
        render, plan = draft_file("render.png", content_fingerprint="sha256:synthetic"), draft_file("plan.png")
        for name, page, server, sent in (
            # The server's list carries no fingerprints, so the same files still count as saved: nothing is sent.
            ("the same files", [render], [draft_file("render.png")], []),
            ("a file the server lacks", [render, plan], [draft_file("render.png")], [["render.png", "plan.png"]]),
            ("a file the page lacks", [render], [draft_file("render.png"), plan], [["render.png"]]),
            ("another file under the same key", [render], [draft_file("render.png", size=65)], [["render.png"]]),
            ("files the server never had", [render], [], [["render.png"]]),
        ):
            with self.subTest(name):
                result = subprocess.run([fixtures.require_node(self), "-e", SERVER_LOAD_SCRIPT, json.dumps(page), json.dumps(server)],
                                        text=True, capture_output=True, cwd=fixtures.ROOT, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr[-2000:])
                self.assertEqual(json.loads(result.stdout), sent)


class StaleQuoteSavesBrowserTest(unittest.TestCase):
    def test_second_browser_is_told_at_once_and_keeps_its_work(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-stale-quote-saves.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=900,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        for path in ('outputPrice', 'dashboard', 'analysis', 'stoppedExcel'):
            self.assertNotEqual(evidence[path]['copy'], evidence[path]['quote'], path)
        self.assertEqual(evidence['outputPrice']['dialog'], 'Quote not saved')
        self.assertGreaterEqual(evidence['outputPrice']['refused'], 1)
        # After Close, Back to Dashboard, the brand, Logout and a new sign-in all keep the held work and ask again.
        self.assertEqual(evidence['outputPrice']['exits'], ['Back to Dashboard', 'the brand', 'Logout', 'a new sign-in'])
        self.assertEqual(evidence['stepTab']['reopened'], evidence['stepTab']['quote'])
        # Step tabs and Back to Dashboard send nothing for an unchanged reopened quote; a price and a file then save once each.
        self.assertEqual((evidence['unchanged']['sentWhileUnchanged'], evidence['unchanged']['savesAfterChanges']), (0, 2))
        self.assertEqual(evidence['analysis']['lines'], ['carpet', 'spotlight'])


if __name__ == '__main__':
    unittest.main()
