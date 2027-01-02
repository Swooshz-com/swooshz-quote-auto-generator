"""#209 review rows on each tab's browser copy (PR 522 G2 L1, L2, L4 and G2d L8), on the production app.js code.

`tests/tab_recovery_rows.cjs` runs the code with a synthetic window; the rendered paths (a line decision then a
refresh, the earlier build's files, the boot check's file reads) are in `scripts/playwright-tab-recovery.mjs`.
Synthetic data only: no server, provider or paid AI.
"""
from __future__ import annotations

import copy
import json
import subprocess
import unittest

from tests import test_webapp as fixtures
from webapp import server as s


def run_case(test: unittest.TestCase, name: str, data=None):
    command = [fixtures.require_node(test), "tests/tab_recovery_rows.cjs", name]
    if data is not None:
        command.append(json.dumps(data))
    completed = subprocess.run(command, cwd=fixtures.ROOT, text=True, capture_output=True, timeout=60)
    test.assertEqual(completed.returncode, 0, completed.stderr[-4000:])
    return json.loads(completed.stdout)


class PicturesFollowTest(unittest.TestCase):
    def test_a_quote_opens_before_its_pictures_only_when_nothing_waits_for_them(self):
        result = run_case(self, "picturesFollow")
        self.assertEqual([name for name, may in result["mayFollow"].items() if may], ["same", "sent whole", "no file list"])
        self.assertEqual([result["atOnce"], result["waitsForOwed"]], [True, True])
        self.assertEqual(result["prints"], ["fingerprint of a", "fingerprint of b"])
        self.assertEqual(result["leftMeanwhile"], {"loaded": ["", ""], "persisted": 0, "holds": "quote-synthetic-2"})
        here = {"coming": True, "loaded": ["a", "b"], "owed": False, "still": False, "persisted": 2, "drawn": True}
        self.assertEqual(result["read"], {**here, "reads": 1})
        # Each read stopped at its limit is followed by one with a longer limit, four in all.
        self.assertEqual(result["slow"], {**here, "reads": 3})
        lost = {"coming": True, "loaded": ["", ""], "owed": False, "still": False, "persisted": 0, "drawn": True}
        self.assertEqual(result["never"], {**lost, "reads": 4})
        # One that the connection or the server failed is asked once more (PR 787 G2 L4).
        self.assertEqual(result["lostOnce"], {**here, "reads": 2})
        self.assertEqual(result["refused"], {**lost, "reads": 2})
        # What waits for the pictures, such as a PDF whose pages are counted with theirs, does not wait for good.
        self.assertEqual(result["waitEnds"], True)
        # A file change held back is sent once the pictures are here, also when no save waits for this read (G2 L3).
        self.assertEqual(result["sentAfterLimit"], {"owed": True, "sent": 1, "heldBack": False})
        # A picture taken out or added elsewhere is not this page's change, so no save sends this page's list over it.
        self.assertEqual(result["removedElsewhere"], {**lost, "reads": 1, "loaded": ["", "b"], "persisted": 1})
        self.assertEqual(result["addedElsewhere"], {**here, "reads": 1})


VERSION = "a" * 64
SECTIONS = [
    {"id": "synthetic-floors", "title": "Floors", "lines": [
        {"id": "row-carpet", "tag": "Include", "text": "Synthetic carpet tile"},
        {"id": "row-vinyl", "source_line_item_id": "item-vinyl", "tag": "Exclude", "block_x": "Unmatched", "text": "Synthetic vinyl strip"},
    ]},
    {"id": "synthetic-features", "title": "Features", "lines": [
        {"id": "row-sculpture", "tag": "Custom", "custom_pricing": True, "custom_confirmed": False,
         "text": "Synthetic kinetic sculpture"},
    ]},
]
ROWS = [
    {"source_basis_line_id": "row-carpet", "description": "Synthetic carpet tile", "quantity": 36, "unit": "sqm",
     "deferred_pricing": "synthetic-deferral-receipt"},
    {"source_basis_line_id": "item-vinyl", "description": "Synthetic vinyl strip", "quantity": 4, "unit": "m"},
    {"source_basis_line_id": "row-sculpture", "description": "Synthetic kinetic sculpture", "quantity": 1, "unit": "nos"},
]


def acknowledged_draft(**fields):
    """A draft as the page's comparison key holds it after a whole-quote save (savedAt and the view left out)."""
    draft = {
        "version": 1, "profileId": "default", "pricingReferenceId": "synthetic-pricing", "pricingReferenceSource": "bundled",
        "quoteDetails": {"client": {"name": "Synthetic Client"}},
        "quoteBasis": s.canonical_quote_basis(s.quote_basis_from_sections(SECTIONS)),
        "quoteBasisSections": copy.deepcopy(SECTIONS), "lineItems": copy.deepcopy(ROWS),
        "outputRows": [{"source_basis_line_id": "row-carpet", "unit_price_override": "12.00"}],
        "originalOutputRows": [{"source_basis_line_id": "row-carpet"}],
        "pricingMatches": [{"source_basis_line_id": "row-carpet"}],
        "basisConfirmed": True, "outputRevision": 3,
    }
    draft.update(fields)
    return draft


def decisions(lines=(), rows=(), output_revision=4, clear_output=False):
    draft = {"basisConfirmed": False, "outputRevision": output_revision}
    if clear_output:
        draft.update(outputRows=[], originalOutputRows=[])
    return {"session_id": "quote-synthetic-1", "expected_draft_version": VERSION, "lines": list(lines),
            "line_items": list(rows), "draft": draft}


def row_decision(row_id, **fields):
    return {"source_basis_line_id": row_id, **{key: fields.get(key) for key in s.QUOTE_LINE_DECISION_ROW_FIELDS}}


class TabRecoveryRowsTest(unittest.TestCase):
    def test_the_first_script_and_the_page_name_a_tabs_records_alike(self):
        static = fixtures.ROOT / "webapp" / "static"
        first, app = [(static / name).read_text(encoding="utf-8") for name in ("tab-open.js", "app.js")]
        for one, other in (("static ID_KEY", "const TAB_ID_SESSION_KEY"), ("static SEEN_KEY", "const TAB_SEEN_STORAGE_KEY")):
            name = first.split(one + ' = "', 1)[1].split('"', 1)[0]
            self.assertIn(f'{other} = "{name}";', app)

    def test_a_chat_proposal_not_yet_decided_is_not_saved_work(self):
        # PR 522 G2 L1: with the proposal (or the chat still running) the copy holds work the server lacks, so a newer
        # server copy on refresh asks first; once applied or kept, the copy is clean again.
        result = run_case(self, "chatProposal")
        self.assertEqual(result["idle"], VERSION)
        self.assertEqual(result["proposal"], "")
        self.assertEqual(result["running"], "")
        self.assertEqual(result["decided"], VERSION)

    def test_an_open_proposal_is_stored_beside_the_acknowledgement(self):
        # PR 554 G2 L1: the copy keeps what the server acknowledged while a proposal is open, so a refresh before
        # Discard does not lose it and a later newer server save gives no false "Quote not saved".
        result = run_case(self, "chatProposal")
        acknowledged = {"version": VERSION, "draft": result["idleStored"]["draft"]}
        self.assertTrue(acknowledged["draft"])
        self.assertIsNotNone(result["proposalStored"], "an open proposal dropped the acknowledgement from the copy")
        self.assertEqual(result["idleStored"], {**acknowledged, "open": False})
        self.assertEqual(result["proposalStored"], {**acknowledged, "open": True})
        # Signing in again drops the chat from the copy: a proposal is then no open work, an interrupted job still is.
        self.assertEqual(result["proposalDroppedStored"], {**acknowledged, "open": False})
        self.assertEqual(result["runningDroppedStored"], {**acknowledged, "open": True})

    def test_idle_clean_up_keeps_a_copy_with_unsaved_work(self):
        # PR 522 G2 L2: two days idle, a held copy and its view stay (its files too: its id is not returned); a clean,
        # view-only or recently seen tab is handled as before. #209: so does one closed before its last change was saved,
        # with a new quote still on Upload, or while a box held something the quote could not take. #429: a file that was not added keeps a new quote's
        # copy, and not that of a saved quote.
        result = run_case(self, "idleCleanup")
        ids = result["ids"]
        self.assertEqual(result["removed"], sorted([ids[tab] for tab in ("clean", "viewOnly", "emptyQuote", "savedQuoteFile", "otherQuoteFile")]))
        self.assertEqual(result["kept"], sorted([
            *(f"{name}:{ids[tab]}" for name in ("swooshz_quote_session_v2", "swooshz_tab_seen_v1") for tab in ("closedUnsaved", "closedEntry", "newQuote", "newQuoteFile")),
            f"swooshz_quote_session_v2:{ids['held']}", f"swooshz_workspace_view_v2:{ids['held']}",
            f"swooshz_tab_seen_v1:{ids['held']}",
            f"swooshz_quote_session_v2:{ids['recent']}", f"swooshz_tab_seen_v1:{ids['recent']}",
        ]))

    def test_a_closed_tabs_quote_keeps_this_tabs_red_cards_only_of_the_same_sign_in(self):
        # #429 row 34: what an earlier person's copy in this tab names is not for the one signed in now.
        for own, files in (("scope-1", ["closed.pdf", "own.pdf"]), ("scope-2", ["closed.pdf"])):
            with self.subTest(own=own):
                self.assertEqual(run_case(self, "ownRedCards", {"own": own}), [[True, files]])

    def test_a_change_of_person_takes_only_other_peoples_records(self):
        # #209 row 68: Logout clears every window's records; somebody else's sign-in clears all but theirs, a copy cut short
        # included as long as it names them. Row 42: storage the browser refuses stops nothing.
        result = run_case(self, "recordsByPerson")
        self.assertEqual(result["signedOut"], ["swooshz_other_app"])
        self.assertEqual(result["next"], [
            "swooshz_auth_recovery_v2:b", "swooshz_other_app", "swooshz_quote_session_v2:b", "swooshz_quote_session_v2:c",
            "swooshz_tab_seen_v1:b", "swooshz_workspace_view_v2:b"])

    def test_windows_tell_each_other_of_a_sign_out(self):
        # #209 row 36: the window that signs out does not hear itself, and a browser without the channel goes on in silence.
        self.assertEqual(run_case(self, "windowsTellEachOther"),
                         {"one": [], "two": [["out", "first"], ["in", "next"]], "without": []})

    def test_the_boot_sign_in_check_reads_no_stored_file_while_it_has_its_list(self):
        # PR 522 G2d L8: the files are read once, when there is no list (an earlier build's store, or after a purge);
        # every other boot answers from the list, and a write by another sign-in still makes the next boot purge.
        steps = {step["name"]: step for step in run_case(self, "fileScopes")}
        key = "swooshz_session_file_scopes_v1"
        first = steps["first boot, another sign-in's file"]
        self.assertEqual((first["value"], first["reads"], json.loads(first["list"][key])), (True, 1, ["scope-new", "scope-old"]))
        self.assertEqual((steps["next boot"]["value"], steps["next boot"]["reads"]), (True, 1))
        self.assertEqual(steps["purge"]["list"], {})
        self.assertEqual(steps["write with no list"]["list"], {})
        after = steps["boot after purge"]
        self.assertEqual((after["value"], after["reads"], json.loads(after["list"][key])), (False, 2, ["scope-new"]))
        own = steps["boot, own files only"]
        self.assertEqual((own["value"], own["reads"]), (False, 2))
        other = steps["boot, another sign-in's file"]
        self.assertEqual((other["value"], other["reads"], json.loads(other["list"][key])),
                         (True, 2, ["scope-new", "scope-other"]))
        # A file another tab stored during the boot's read is still found by the next sign-in's boot.
        self.assertEqual(steps["boot, a file written during its read"]["reads"], 3)
        self.assertIs(steps["next sign-in's boot"]["value"], True)

    def test_a_sign_in_list_that_cannot_be_written_is_dropped(self):
        # PR 554 G2 L2: with storage full, a file stored by another sign-in is missing from the old list, so the list
        # goes and every boot reads the files until a list can be written again.
        key = "swooshz_session_file_scopes_v1"
        result = run_case(self, "fileScopesRefusedWrite")
        self.assertEqual(result["listAfterWrite"], {})
        self.assertEqual((result["whileFull"], result["readsWhileFull"]), (True, 1))
        self.assertEqual((result["nextBoot"], result["reads"], json.loads(result["list"][key])), (True, 2, ["scope-a", "scope-b"]))

    def test_a_save_holds_its_file_list_back_while_the_server_may_hold_a_file_not_loaded(self):
        # PR 554 G2 H1: the server replaces a quote's files with any list it gets. The rendered paths are in
        # scripts/playwright-earlier-build-tab.mjs.
        result = run_case(self, "unloadedFiles")
        for name, held in {
            "everyFileLoaded": False, "noFiles": False, "imageNotLoaded": True, "logoNotLoaded": True, "serverHoldsIt": True,
            "serverNotAsked": True, "serverAnsweredForAnotherQuote": True,
            # Nothing on the server to keep: the files that are loaded must still be saved. A file the server has under
            # another key is one staff took out (PR 568 G2 M1); the same content added again is found when it is read.
            "serverLacksIt": False, "serverListsAFileUnderAnotherKey": False, "neverSaved": False,
        }.items():
            with self.subTest(name):
                self.assertIs(result[name], held)
        loaded = result["loaded"]
        self.assertEqual([(image["session_file_key"], image["data_url"]) for image in loaded["images"]],
                         [("image-1", "data:image/png;base64,AQ==")])
        self.assertEqual((loaded["logo"]["session_file_key"], loaded["logo"]["data_url"]), ("logo-1", "data:image/png;base64,Ag=="))
        self.assertEqual(loaded["shown"], ["files", "logo", "controls"])
        self.assertIs(loaded["holdsBack"], False)
        self.assertEqual(result["loadedContentStays"], {"image": "data:image/png;base64,AA==", "shown": []})

    def test_a_file_list_counts_as_saved_only_when_the_server_confirmed_it(self):
        # PR 554 G2 M2. The rendered paths are in scripts/playwright-saved-file-list.mjs.
        result = run_case(self, "savedFileLists")
        whole = ["image-1", "logo-1"]
        # The save that waited sends every file or none, never the part it read before the lost file was loaded.
        self.assertEqual(result["queued"], {"lists": [None, whole], "files": whole, "confirmed": True})
        unanswered = result["unanswered"]
        self.assertEqual((unanswered["listsWhileHeld"], unanswered["confirmedWhileHeld"]), ([None], False))
        self.assertEqual((unanswered["lists"], unanswered["files"], unanswered["confirmed"]), ([None, whole], whole, True))
        self.assertEqual(result["reopened"], {"confirmedBySave": True, "confirmedByOtherList": False})
        self.assertEqual(result["priced"], {"countsAsSaved": True, "withAFileOwed": False})
        # #250: what a pricing review removed is not a change by staff (whole quotes: scripts/e2e-quote-flow.mjs).
        self.assertEqual(result["reviewed"], {"reviewAlone": 0, "typedPrice": 1, "addedFile": 1})

    def test_a_list_is_owed_until_the_server_confirmed_staffs_change(self):
        # Also when nothing holds the list back any more: no save has sent it yet (PR 568 G2 H2).
        self.assertEqual(run_case(self, "owedFileList"), {
            "unchanged": False, "added": True, "removedBesideALostOne": True, "logoReplaced": True,
            "refreshedWithAChange": True, "everyLostFileRemoved": True, "onlyTheLogoRemoved": True, "serverSaysTheSame": False, "sent": False,
            "changedWhileSent": True, "lostEverywhere": False})

    def test_only_the_apps_own_whole_answer_tells_what_the_server_holds(self):
        # PR 568 G2 H1, M1 and L1. The rendered paths are in scripts/playwright-saved-file-list.mjs.
        result = run_case(self, "readBeforeASave")
        # The file added stays owed until a save sent it, whatever the server answers (PR 568 G2 H2).
        answered = {"held": False, "owed": True, "loaded": True, "copyMay": True, "limited": True, "askedAgain": 0, "heldAtEnd": False}
        # No answer: the list stays held back and the added file owed, until the server does answer. One read is enough then.
        unanswered = {"held": True, "owed": True, "loaded": False, "copyMay": False, "limited": True, "askedAgain": 1, "heldAtEnd": False}
        self.assertEqual(result["whole"], answered)
        # The app's own "Not found": a copy needs nothing more from the server, and a save still sends no list.
        self.assertEqual(result["appsNotFound"], {**unanswered, "copyMay": True})
        for name in ("proxysNotFound", "otherNotFound", "unavailable", "unreachable", "cutOff", "noList", "withoutContent", "otherQuote"):
            with self.subTest(name):
                self.assertEqual(result[name], unanswered)
        # A file the server lacks: the list goes without it, no save asks again, and it never gets a removed file's content.
        self.assertEqual(result["lacking"], {"reads": 1, "held": False, "contents": ["", "data:image/png;base64,AQ=="]})
        self.assertEqual(result["late"], {"reads": 1, "owedMeanwhile": True, "answered": True, "heldAtEnd": False, "savesStarted": 1})
        self.assertEqual(result["lateWhileBusy"], {"answered": True, "savesStarted": 0, "owed": True})
        self.assertEqual(result["outdated"], {"used": False, "held": False})

    def test_a_read_that_never_answers_is_waited_for_a_minute_at_most(self):
        # #209 row 24: "Save as a new quote" waited for the whole read, up to 8 minutes, and every later press for the same one.
        result = run_case(self, "stalledRead")
        self.assertEqual(result["save"], {"seconds": 8})
        self.assertEqual(result["copy"], {"value": False, "seconds": 60})
        self.assertEqual(result["copyAgain"], {"value": True, "seconds": 0})
        # A slow line still gets twice the time after each read stopped at its limit; the read beside it has the first limit.
        self.assertEqual(result["reads"], [60, 120, 240, 480, 60])
        self.assertEqual(result["asked"], {"early": 1, "afterAMinute": 2})
        # Staff who only go on changing the quote get the file list saved within a minute or so of the server being well.
        self.assertTrue(all(seconds <= 60 for seconds in result["savedAfter"].values()), result["savedAfter"])
        # The first answer counts for what waits on either read, so nothing waits on with the files already here.
        for wait in ("copy", "save"):
            with self.subTest(wait):
                self.assertEqual({key: result["eitherRead"][wait][key] for key in ("seconds", "reads", "held", "told")},
                                 {"seconds": 2, "reads": 2, "held": False, "told": []})
        # #209 row 34: the page can say that the change is not saved once the read ends without an answer.
        self.assertEqual(result["told"], {"unanswered": [60], "late": [], "lateHeld": False})

    def test_the_servers_logo_stays_while_the_new_one_has_no_content(self):
        self.assertEqual(run_case(self, "keptLogo"), {
            "newLogoLost": ["image-1", "old-logo"], "logoSet": ["image-1", "third-logo"], "logoRemoved": ["image-1"],
            "anotherQuote": ["image-1"], "serverHasNone": ["image-1"]})

    def test_earlier_files_read_for_a_cleared_copy_are_not_stored_again(self):
        # PR 554 G2 L4: the check compared the current recovery epoch with itself.
        self.assertEqual(run_case(self, "earlierFilesAfterAClear"), {"answersFirst": ["image-1"], "clearedFirst": []})

    def test_a_file_the_server_lacks_never_shows_another_files_content(self):
        # PR 554 G2 H1: the draft names both files, the server holds only the second one's content.
        named = [{"name": f"render-{n}.png", "type": "image/png", "size": n, "session_file_key": f"key-{n}"} for n in (1, 2)]
        files = [{**named[1], "file_role": "reference", "data_url": "data:image/png;base64,Ag=="}]
        self.assertEqual(run_case(self, "serverFilesByName", {"images": named, "files": files}),
                         [["render-1.png", ""], ["render-2.png", "data:image/png;base64,Ag=="]])
        # Nor does a file the draft does not name, as one staff took out elsewhere (PR 568 G2 M1): it shows under its own name.
        removed = [{**files[0], "session_file_key": "older-key", "name": "older.png", "size": 9}]
        self.assertEqual(run_case(self, "serverFilesByName", {"images": named[:1], "files": removed}),
                         [["render-1.png", ""], ["older.png", "data:image/png;base64,Ag=="]])
        # A draft from before files had keys still gets its file, whatever the file is called.
        self.assertEqual(run_case(self, "serverFilesByName", {"images": [{**named[0], "session_file_key": ""}], "files": removed}),
                         [["render-1.png", "data:image/png;base64,Ag=="]])

    def test_line_items_in_another_order_are_the_same_draft(self):
        # The page re-sorts its line items after a tick or X; the server keeps its order. Only that order is no change.
        draft = acknowledged_draft()
        moved = copy.deepcopy(draft)
        moved["lineItems"].reverse()
        changed = copy.deepcopy(moved)
        changed["lineItems"][0]["quantity"] = 5
        sections = copy.deepcopy(draft)
        sections["quoteBasisSections"].reverse()
        prints = run_case(self, "draftFingerprints", {"draft": draft, "moved": moved, "changed": changed, "sections": sections})
        self.assertEqual(prints["moved"], prints["draft"])
        self.assertNotEqual(prints["changed"], prints["draft"])
        self.assertNotEqual(prints["sections"], prints["draft"])

    def test_a_line_decision_works_out_the_draft_the_server_saves(self):
        # PR 522 G2 L4: the page's copy of the server's merge (save_quote_line_decisions) gives the same draft, so a
        # line decision saved on its own keeps the acknowledgement instead of a false "Quote not saved".
        line = lambda line_id, tag, source="", **flags: {"section_id": SECTIONS[0 if line_id != "row-sculpture" else 1]["id"],
                                                          "id": line_id, "source_line_item_id": source, "tag": tag, **flags}
        cases = {
            "tick out": decisions([line("row-carpet", "Exclude")], [row_decision("row-carpet")]),
            "tick back in": decisions([line("row-vinyl", "Exclude", "item-vinyl")],
                                      [row_decision("item-vinyl", reincluded_catalog_selection="synthetic-catalogue-key")]),
            "custom flags": decisions([line("row-sculpture", "Custom", custom_pricing=True, custom_confirmed=True)]),
            "row only, output cleared": decisions(rows=[row_decision("row-carpet", deferred_pricing="synthetic-new-receipt")],
                                                  clear_output=True),
            # #209 row 122: the block whose X took a line out is named with the decision, and ends with the next one.
            "a block's X": decisions([line("row-carpet", "Exclude", block_x="Matched"), line("row-vinyl", "Include", "item-vinyl")]),
            "older output revision": decisions([line("row-carpet", "Exclude")], output_revision=1),
            # #209 row 30: a standard row's tick is also kept by its id, where the draft holds that record.
            "standard row out": decisions([line("row-carpet", "Exclude")]),
            "standard row on a custom price": decisions([line("row-vinyl", "Custom", "item-vinyl")]),
        }
        kept_by_id = {"standard row out": ("row-carpet", "Include", "Exclude"), "standard row on a custom price": ("row-vinyl", "Include", "Confirm")}
        for name, payload in cases.items():
            with self.subTest(name):
                acknowledged = acknowledged_draft()
                row_id, before, after = kept_by_id.get(name, ("", "", ""))
                if row_id:
                    acknowledged["standardServiceRows"] = {row_id: before}
                request = s.quote_line_decision_request(copy.deepcopy(payload))
                self.assertIsNotNone(request)
                saved = s.merge_quote_line_decisions(copy.deepcopy(acknowledged), request)
                # The server rebuilds the basis text from the sections when it saves the draft.
                saved["quoteBasis"] = s.canonical_quote_basis(s.quote_basis_from_sections(
                    s.canonical_quote_basis_sections({"quote_basis_sections": saved["quoteBasisSections"]})))
                result = run_case(self, "lineDecisionDraft", {"acknowledged": json.dumps(acknowledged), "payload": payload})
                self.assertEqual(result["draft"], saved)
                self.assertEqual(saved.get("standardServiceRows"), {row_id: after} if row_id else None)
                self.assertTrue(result["sameFromObject"])
                self.assertTrue(result["acknowledgedUnchanged"])

        # What the server answers "unsaved" (a line or row the saved draft lacks) the page cannot work out either.
        for name, payload in {
            "missing line": decisions([line("row-missing", "Exclude")]),
            "missing row": decisions(rows=[row_decision("row-missing")]),
        }.items():
            with self.subTest(name):
                request = s.quote_line_decision_request(copy.deepcopy(payload))
                with self.assertRaises(s.QuoteLineDecisionsUnsaved):
                    s.merge_quote_line_decisions(acknowledged_draft(), request)
                result = run_case(self, "lineDecisionDraft", {"acknowledged": json.dumps(acknowledged_draft()), "payload": payload})
                self.assertIsNone(result["draft"])


if __name__ == "__main__":
    unittest.main()
