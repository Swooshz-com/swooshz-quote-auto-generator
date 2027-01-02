"""Upload counts its files right and says what it does with each (#384 rows 45 and 46): the page's own code on made-up files,
their reads held where the order matters. The real page is walked by tests.test_upload_reads_browser."""
import json
import re
import unittest
from pathlib import Path

from tests.test_error_codes import run_page
from webapp import model_intake

UPLOADS = r"""
// Only what this build of the page has is loaded, so an older build answers with what staff read there.
const has = (name) => source.includes(`\nfunction ${name}(`) || source.includes(`\nasync function ${name}(`);
const MIB = 1024 * 1024;
// A file is its name: the same name is the same content. held: read when released. broken: cannot be read.
// slice: the same bytes under another type, as a browser's File gives them.
const file = (name, { size = 10, type = "image/png", held = false, broken = false } = {}) => ({ name, size, type, held, broken,
  slice: (_from, _to, sliced) => file(name, { size, type: sliced, held, broken }) });
const booths = (from, to, options) => Array.from({ length: to - from + 1 }, (_, index) => file(`booth${from + index}`, options));
const upload = (names) => {
  // listed: a file the quote has, as it stands there.
  const entry = (listed) => (typeof listed === "object" ? listed
    : { name: listed, type: "image/png", size: 10, content_fingerprint: "", data_url: "data:image/png;base64," + listed });
  const state = { images: names.map(entry), browserRecoveryFileOperations: 0 };
  const line = { textContent: "" };
  const popups = [];
  const held = [];
  const reads = [];
  let busy = false;
  const stubs = {
    state, elements: { imageUploadStatus: line }, window: { setTimeout, clearTimeout }, FILE_READ_MAX_MS: 1000, unreadFileMessage: "",
    PdfPageCount: { MAX_MS: 1, of: async (dataUrl) => Number(/(\d+)-pages/.exec(dataUrl)?.[1] || 0) },
    fileToDataUrl: ({ name, type, held: waits, broken }) => new Promise((done, fail) => {
      reads.push(name);
      const read = () => (broken ? fail(new Error("synthetic read failure")) : done(`data:${type};base64,${name}`));
      if (waits) held.push(read); else read();
    }),
    contentFingerprintFromDataUrl: async (dataUrl) => "content " + dataUrl, normalizedContentFingerprint: () => "",
    renderMessages: (messages) => popups.push(...messages), renderFiles() {}, quoteHasDerivedResults: () => false, setWorkflowStage() {},
    currentGenerator: () => ({ imageNoun: "reference file" }), keepQuoteChange() {},
    // No file of the quote is missing, and each chosen one is wanted until the end: tests.test_upload_marks_browser has the others.
    draftFileContents: { lost: () => [], placesOf: () => new Map() }, uploadCards: { noteChosen() {} },
    filesWaiting: { during: (files, add) => add(() => files.map(() => true)) },
    refusedFileMessage: "", appIsBusy: () => busy, setDashboardLoadingState: (on) => { busy = on; },
  };
  const constants = ["ERROR_CODES", "MAX_REFERENCE_IMAGES", "MAX_REFERENCE_IMAGE_MIB", "MAX_REFERENCE_PDF_MIB", "MAX_REFERENCE_TOTAL_MIB", "MAX_REFERENCE_PDF_PAGES",
    "ACCEPTED_REFERENCE_FILE_TYPES", ...["DESIGN_FILE_TYPES", "MAX_DESIGN_FILE_MIB", "ACCEPTED_REFERENCE_FILES_MESSAGE", "FILE_BEING_READ_MESSAGE", "uploadLine"]
      .filter((name) => source.includes(`\nconst ${name} = `))];
  const names_ = ["withErrorCode", "showFileRefusal", "refuseReferenceFiles", "designFileType", "isAcceptedReferenceFile", "referenceFileType", "isPdfReference",
    "isDesignReference", "referenceFileHasPayload", "isSecondDesign", "referencePdfPages",
    "readChosenFile", "filesToImageEntries", "referenceFileEntry", "imageDuplicateKey", "uniqueImageEntries", "imageCapacity", "takesReferenceFiles", "showUploadLine", "setImageUploadStatus",
    "sayUploadResult", "withReferenceFileRead", "referenceFileIsTooLarge", "addReferenceFiles", "readImagesFromFiles", "removeImageAt",
    "withBrowserRecoveryFileOperation", "waitForDraftFileReads", "filesAreReadForAnalysis"].filter(has);
  const page = load(constants, names_, stubs, `{ choose: (files) => withBrowserRecoveryFileOperation(() => readImagesFromFiles(files)), remove: removeImageAt,
    mayStart: ${has("filesAreReadForAnalysis") ? "filesAreReadForAnalysis" : "null"}, unread: () => unreadFileMessage }`);
  return {
    choose: page.choose, remove: page.remove, mayStart: page.mayStart, reads, popups,
    line: () => line.textContent,
    release: () => held.splice(0).forEach((read) => read()),
    types: () => state.images.map(({ name, type, data_url }) => [name, type, data_url.split(";")[0]]),
    result: () => ({ names: state.images.map((image) => image.name), line: line.textContent, popups, unread: page.unread() }),
  };
};
const answer = (work) => work().then((out) => console.log(JSON.stringify(out))).catch((error) => { console.error(error); process.exit(1); });
"""
READING = "A file is still being read."
TOO_LARGE = "Choose files up to 48 MiB each."
ONLY = "Add JPG, PNG, WebP, PDF or 3D files (.blend, .fbx, .3ds, .obj, .glb, .zip) only."
TOO_LARGE_3D = "Choose a 3D file up to 128 MiB."
SECOND_3D = "A quote can have one 3D file. Remove the one listed before adding another."
UNREADABLE = "The selected file could not be securely verified. Please try adding it again."


def names(*numbers):
    return [f"booth{number}" for number in numbers]


class UploadCase(unittest.TestCase):
    def upload(self, script):
        return run_page(self, UPLOADS + "answer(async () => {" + script + "});", None)


class CountTest(UploadCase):
    def test_files_already_on_the_quote_take_no_free_place(self):
        seen = self.upload('const page = upload(["booth1", "booth2", "booth3", "booth4", "booth5"]); await page.choose(booths(3, 7)); return page.result();')
        self.assertEqual(seen["names"], names(*range(1, 8)))
        self.assertEqual(seen["line"], "2 new reference files added. 3 duplicate files skipped.")
        self.assertEqual(seen["popups"], [])

    def test_only_the_new_files_past_the_eighth_are_counted_as_skipped(self):
        seen = self.upload('const page = upload(["booth1", "booth2", "booth3", "booth4", "booth5"]); await page.choose(booths(4, 13)); return { ...page.result(), reads: page.reads.length };')
        self.assertEqual(seen["names"], names(*range(1, 9)))
        self.assertEqual(seen["line"], "3 new reference files added. 2 duplicate files skipped. 5 files skipped because the maximum is 8.")
        self.assertEqual(seen["popups"], ["5 files skipped because the maximum is 8. Code: UPLOAD_LIMIT_EXCEEDED."])

        # The rest is not even read.
        self.assertEqual(seen["reads"], 8)

    def test_two_choices_read_at_once_never_make_more_than_eight(self):
        seen = self.upload('''const page = upload(["booth1"]);
          const slow = page.choose(booths(2, 5, { held: true })); await page.choose(booths(6, 10)); page.release(); await slow; return page.result();''')
        self.assertEqual(seen["names"], names(1, 6, 7, 8, 9, 10, 2, 3))
        self.assertTrue(seen["line"].endswith("2 new reference files added. 2 files skipped because the maximum is 8."), seen["line"])
        self.assertEqual(seen["popups"], ["2 files skipped because the maximum is 8. Code: UPLOAD_LIMIT_EXCEEDED."])

    def test_a_choice_that_finds_the_quote_full_after_its_read_says_so(self):
        seen = self.upload('''const page = upload([]);
          const slow = page.choose([file("late", { held: true })]); await page.choose(booths(1, 8)); page.release(); await slow; return page.result();''')
        self.assertEqual(seen["names"], names(*range(1, 9)))
        self.assertTrue(seen["line"].endswith("1 file skipped because the maximum is 8."), seen["line"])

    def test_a_file_that_cannot_be_read_is_left_out_alone(self):
        seen = self.upload('''const page = upload([]); await page.choose([file("booth1"), file("bad", { broken: true }), file("booth2")]); return page.result();''')
        self.assertEqual(seen["names"], names(1, 2))
        self.assertEqual(seen["line"], f"2 new reference files added. 1 file skipped. {UNREADABLE}")
        self.assertEqual(seen["popups"], [f"1 file skipped. {UNREADABLE} Code: FILE_UNREADABLE."])
        # What Dashboard, Logout and a start of the analysis that waited for the read say.
        self.assertEqual(seen["unread"], f"{UNREADABLE} Code: FILE_UNREADABLE.")


class WordsTest(UploadCase):
    def test_only_the_file_over_the_limit_is_left_out(self):
        seen = self.upload('''const page = upload([]); await page.choose([file("large", { size: 57 * MIB }), ...booths(1, 8)]); return page.result();''')
        self.assertEqual(seen["names"], names(*range(1, 9)))
        self.assertEqual(seen["line"], f"8 new reference files added. 1 file skipped. {TOO_LARGE}")
        self.assertEqual(seen["popups"], [f"1 file skipped. {TOO_LARGE} Code: UPLOAD_LIMIT_EXCEEDED."])

    def test_a_file_refused_alone_keeps_its_own_sentence(self):
        for options, sentence, code in (("{ size: 57 * MIB }", TOO_LARGE, "UPLOAD_LIMIT_EXCEEDED"), ("{ broken: true }", UNREADABLE, "FILE_UNREADABLE")):
            with self.subTest(code):
                seen = self.upload(f'const page = upload(["booth1"]); await page.choose([file("refused", {options})]); return page.result();')
                self.assertEqual((seen["names"], seen["line"], seen["popups"]), (names(1), sentence, [f"{sentence} Code: {code}."]))

    def test_every_kind_left_out_is_said(self):
        seen = self.upload('''const page = upload(["booth1"]); await page.choose([file("booth1"), file("booth2"), file("large", { size: 57 * MIB }),
          file("bad", { broken: true }), file("notes.txt", { type: "text/plain" })]); return page.result();''')
        self.assertEqual(seen["names"], names(1, 2))
        self.assertEqual(seen["line"], f"1 new reference file added. 1 duplicate file skipped. 1 file skipped. {TOO_LARGE} 1 file skipped. {UNREADABLE} {ONLY}")

    def test_over_128_mib_in_total_nothing_is_added_and_the_other_reason_is_said_too(self):
        seen = self.upload('''const page = upload(["booth1"]); await page.choose([...booths(2, 4, { size: 48 * MIB }), file("large", { size: 57 * MIB })]); return page.result();''')
        self.assertEqual((seen["names"], seen["line"]), (names(1), f"Choose up to 128 MiB of reference files in total. {TOO_LARGE}"))

    def test_the_line_says_a_file_is_being_read_until_the_last_one_is(self):
        seen = self.upload('''const page = upload([]); const lines = [];
          const slow = page.choose([file("slow", { held: true })]); lines.push(page.line());
          await page.choose([file("booth1"), file("large", { size: 57 * MIB })]); lines.push(page.line());
          await page.choose([file("notes.txt", { type: "text/plain" })]); lines.push(page.line());
          page.release(); await slow; lines.push(page.line());
          const next = page.choose([file("next", { held: true })]); lines.push(page.line()); page.release(); await next; lines.push(page.line());
          return lines;''')
        first = f"1 new reference file added. 1 file skipped. {TOO_LARGE}"
        second = f"{first} {ONLY}"
        self.assertEqual(seen, [READING, f"{first} {READING}", f"{second} {READING}", f"{second} 1 new reference file added.", READING, "1 new reference file added."])

    def test_a_file_removed_during_a_read_leaves_no_old_count(self):
        seen = self.upload('''const page = upload(["booth1", "booth2", "booth3"]); const read = page.choose([file("late", { held: true })]);
          page.remove(0); const during = page.line(); page.release(); await read; const after = page.result(); page.remove(0); return [during, after.names, after.line, page.line()];''')
        self.assertEqual(seen, [READING, [*names(2, 3), "late"], "1 new reference file added.", "2 reference files loaded."])

    def test_no_refused_read_leaves_the_words_standing(self):
        for chosen in ('file("bad", { held: true, broken: true })', 'file("booth1", { held: true })', '...booths(2, 4, { held: true, size: 48 * MIB })'):
            with self.subTest(chosen):
                seen = self.upload(f'const page = upload(["booth1"]); const read = page.choose([{chosen}]); const during = page.line(); page.release(); await read; return [during, page.line()];')
                self.assertEqual(seen[0], READING)
                self.assertNotIn(READING, seen[1])
                self.assertTrue(seen[1])


class DesignFileTest(UploadCase):
    """A 3D file is taken beside the pictures (#447): by its ending, as browsers name such files differently or not at all."""

    def test_every_kind_is_taken_whatever_the_browser_calls_it(self):
        seen = self.upload('''const files = [["booth.blend", ""], ["booth.FBX", "application/octet-stream"], ["booth.3ds", "image/x-3ds"], ["booth.obj", "application/x-tgif"],
          ["booth.glb", ""], ["booth.zip", "application/x-zip-compressed"]];
          const out = []; for (const [name, type] of files) { const page = upload(["booth1"]); await page.choose([file(name, { type })]); out.push([page.types()[1] || ["", "", ""], page.line(), page.popups]); } return out;''')
        for (kind, rules), (entry, line, popups) in zip(model_intake.STAFF_DESIGN_FORMATS.items(), seen, strict=True):
            with self.subTest(kind):
                self.assertEqual(entry[0].lower(), f"booth.{kind}")
                # The contents carry the type too: the server reads it from there.
                self.assertEqual(entry[1:], [rules.media_type, f"data:{rules.media_type}"])
                self.assertEqual((line, popups), ("1 new reference file added.", []))

    def test_the_page_takes_exactly_what_the_server_takes(self):
        table = self.upload('return [[...load(["DESIGN_FILE_TYPES"], [], {}, "DESIGN_FILE_TYPES")], load(["MAX_DESIGN_FILE_MIB"], [], {}, "MAX_DESIGN_FILE_MIB"), load(["DESIGN_FILE_TYPES", "REFERENCE_FILE_ACCEPT"], [], {}, "REFERENCE_FILE_ACCEPT")];')
        self.assertEqual(dict(table[0]), {kind: rules.media_type for kind, rules in model_intake.STAFF_DESIGN_FORMATS.items()})
        self.assertEqual({rules.max_bytes for rules in model_intake.STAFF_DESIGN_FORMATS.values()}, {table[1] * 1024 * 1024})
        self.assertIn(f"({', '.join('.' + kind for kind in model_intake.STAFF_DESIGN_FORMATS)})", ONLY)
        html = (Path(__file__).resolve().parents[1] / "webapp" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.search(r'<input id="imageInput"[^>]* accept="([^"]*)"', html)[1], table[2])

    def test_a_kind_that_is_not_taken_is_said(self):
        seen = self.upload('const page = upload(["booth1"]); await page.choose([file("booth.stl", { type: "model/stl" })]); return page.result();')
        self.assertEqual((seen["names"], seen["line"], seen["popups"]), (names(1), ONLY, [f"{ONLY} Code: UNSUPPORTED_MEDIA."]))

    def test_a_3d_file_has_its_own_size_limit(self):
        seen = self.upload('''const page = upload([]); await page.choose([file("booth.blend", { type: "", size: 60 * MIB })]); const taken = page.result();
          const other = upload(["booth1"]); await other.choose([file("booth.blend", { type: "", size: 128 * MIB + 1 })]);
          const beside = upload([]); await beside.choose([file("booth1"), file("booth.blend", { type: "", size: 129 * MIB }), file("large", { size: 57 * MIB })]);
          return [taken, other.result(), other.reads, beside.result()];''')
        self.assertEqual((seen[0]["names"], seen[0]["popups"]), (["booth.blend"], []))
        self.assertEqual((seen[1]["names"], seen[1]["line"], seen[1]["popups"], seen[2]), (names(1), TOO_LARGE_3D, [f"{TOO_LARGE_3D} Code: UPLOAD_LIMIT_EXCEEDED."], []))
        self.assertEqual(seen[3]["line"], f"1 new reference file added. 1 file skipped. {TOO_LARGE} 1 file skipped. {TOO_LARGE_3D}")

    def test_a_quote_takes_one_3d_file(self):
        seen = self.upload('''const three = (name, options) => file(name, { type: "", ...options });
          const page = upload([]); await page.choose([three("one.blend"), file("booth1"), three("two.fbx")]); const together = structuredClone(page.result());
          page.popups.length = 0; page.reads.length = 0; await page.choose([three("three.glb")]); const alone = { ...page.result(), reads: [...page.reads] };
          page.remove(0); await page.choose([three("three.glb")]);
          return [together, alone, page.result()];''')
        self.assertEqual(seen[0]["names"], ["one.blend", "booth1"])
        self.assertEqual(seen[0]["line"], f"2 new reference files added. 1 file skipped. {SECOND_3D}")
        self.assertEqual(seen[0]["popups"], [f"1 file skipped. {SECOND_3D} Code: UPLOAD_LIMIT_EXCEEDED."])
        self.assertEqual((seen[1]["names"], seen[1]["line"], seen[1]["popups"]), (["one.blend", "booth1"], SECOND_3D, [f"{SECOND_3D} Code: UPLOAD_LIMIT_EXCEEDED."]))
        # 128 MiB is not read to be refused.
        self.assertEqual(seen[1]["reads"], [])
        self.assertEqual(seen[2]["names"], ["booth1", "three.glb"])

    def test_two_reads_at_once_never_make_two_3d_files(self):
        seen = self.upload('''const page = upload([]); const slow = page.choose([file("one.blend", { type: "", held: true })]);
          await page.choose([file("two.fbx", { type: "" })]); page.release(); await slow; return page.result();''')
        self.assertEqual(seen["names"], ["two.fbx"])
        self.assertTrue(seen["line"].endswith(f"1 file skipped. {SECOND_3D}"), seen["line"])

    def test_the_listed_3d_file_chosen_again_is_a_duplicate(self):
        seen = self.upload('const page = upload([]); const same = file("one.blend", { type: "" }); await page.choose([same]); await page.choose([same]); return page.result();')
        self.assertEqual((seen["names"], seen["line"], seen["popups"]), (["one.blend"], "1 duplicate file skipped.", []))

    def test_a_3d_file_over_the_total_is_said_as_any_file(self):
        seen = self.upload('const page = upload([]); await page.choose([file("one.blend", { type: "", size: 100 * MIB }), file("booth1", { size: 40 * MIB })]); return page.result();')
        self.assertEqual((seen["names"], seen["line"]), ([], "Choose up to 128 MiB of reference files in total."))


class StartTest(UploadCase):
    """An analysis that waited for a file starts only when no file was turned away meanwhile (#384 rows 47 and 49)."""

    def start(self, on_quote, chosen, before=""):
        return self.upload(f'''const page = upload({json.dumps(on_quote)}); {before} const read = page.choose([{chosen}]); page.popups.length = 0;
          const starts = page.mayStart(); const again = await page.mayStart(); page.release(); await read; return {{ starts: await starts, again, popups: page.popups }};''')

    def test_a_file_turned_away_during_the_wait_stops_the_start_and_is_said(self):
        good = 'file("good", { held: true })'
        for name, on_quote, chosen, said in (
            ("pages", [], 'file("97-pages", { held: true, type: "application/pdf" })', "PDF references can have up to 96 pages in total across PDFs. Code: UPLOAD_LIMIT_EXCEEDED."),
            ("total size", names(1), "...booths(2, 4, { held: true, size: 48 * MIB })", "Choose up to 128 MiB of reference files in total. Code: UPLOAD_LIMIT_EXCEEDED."),
            ("too many", names(*range(1, 8)), "...booths(8, 9, { held: true })", "1 file skipped because the maximum is 8. Code: UPLOAD_LIMIT_EXCEEDED."),
            ("too large", names(1), good + ', file("large", { size: 57 * MIB })', f"1 file skipped. {TOO_LARGE} Code: UPLOAD_LIMIT_EXCEEDED."),
            ("unreadable", names(1), good + ', file("bad", { broken: true })', f"1 file skipped. {UNREADABLE} Code: FILE_UNREADABLE."),
            ("type", names(1), good + ', file("notes.txt", { type: "text/plain" })', f"{ONLY} Code: UNSUPPORTED_MEDIA."),
        ):
            with self.subTest(name):
                seen = self.start(on_quote, chosen)
                self.assertEqual((seen["starts"], seen["again"], seen["popups"][-1:]), (False, False, [said]))

    def test_a_file_that_is_taken_or_was_turned_away_before_the_press_stops_nothing(self):
        for name, chosen, before in (
            ("taken", 'file("good", { held: true })', ""),
            ("there already", 'file("booth1", { held: true })', ""),
            ("said before", 'file("good", { held: true })', 'await page.choose([file("large", { size: 57 * MIB })]);'),
        ):
            with self.subTest(name):
                self.assertEqual(self.start(names(1), chosen, before), {"starts": True, "again": False, "popups": []})


if __name__ == "__main__":
    unittest.main()
