"""Upload counts its files right and says what it does with each (#384 rows 45 and 46): the page's own code on made-up files,
their reads held where the order matters. The real page is walked by tests.test_upload_reads_browser."""
import json
import unittest

from tests.test_error_codes import run_page

UPLOADS = r"""
// Only what this build of the page has is loaded, so an older build answers with what staff read there.
const has = (name) => source.includes(`\nfunction ${name}(`) || source.includes(`\nasync function ${name}(`);
const MIB = 1024 * 1024;
// A file is its name: the same name is the same content. held: read when released. broken: cannot be read.
const file = (name, { size = 10, type = "image/png", held = false, broken = false } = {}) => ({ name, size, type, held, broken });
const booths = (from, to, options) => Array.from({ length: to - from + 1 }, (_, index) => file(`booth${from + index}`, options));
const upload = (names) => {
  const entry = (name) => ({ name, type: "image/png", size: 10, content_fingerprint: "", data_url: "data:image/png;base64," + name });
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
    refusedFileMessage: "", appIsBusy: () => busy, setDashboardLoadingState: (on) => { busy = on; },
  };
  const constants = ["ERROR_CODES", "MAX_REFERENCE_IMAGES", "MAX_REFERENCE_IMAGE_MIB", "MAX_REFERENCE_PDF_MIB", "MAX_REFERENCE_TOTAL_MIB", "MAX_REFERENCE_PDF_PAGES",
    "ACCEPTED_REFERENCE_FILE_TYPES", "ACCEPTED_REFERENCE_FILES_MESSAGE", ...["FILE_BEING_READ_MESSAGE", "uploadLine"].filter((name) => source.includes(`\nconst ${name} = `))];
  const names_ = ["withErrorCode", "showFileRefusal", "refuseReferenceFiles", "isAcceptedReferenceFile", "referenceFileType", "isPdfReference", "referencePdfPages",
    "readChosenFile", "filesToImageEntries", "referenceFileEntry", "imageDuplicateKey", "uniqueImageEntries", "imageCapacity", "showUploadLine", "setImageUploadStatus",
    "sayUploadResult", "withReferenceFileRead", "referenceFileIsTooLarge", "addReferenceFiles", "readImagesFromFiles", "removeImageAt",
    "withBrowserRecoveryFileOperation", "waitForDraftFileReads", "filesAreReadForAnalysis"].filter(has);
  const page = load(constants, names_, stubs, `{ choose: (files) => withBrowserRecoveryFileOperation(() => readImagesFromFiles(files)), remove: removeImageAt,
    mayStart: ${has("filesAreReadForAnalysis") ? "filesAreReadForAnalysis" : "null"}, unread: () => unreadFileMessage }`);
  return {
    choose: page.choose, remove: page.remove, mayStart: page.mayStart, reads, popups,
    line: () => line.textContent,
    release: () => held.splice(0).forEach((read) => read()),
    result: () => ({ names: state.images.map((image) => image.name), line: line.textContent, popups, unread: page.unread() }),
  };
};
const answer = (work) => work().then((out) => console.log(JSON.stringify(out))).catch((error) => { console.error(error); process.exit(1); });
"""
READING = "A file is still being read."
TOO_LARGE = "Choose files up to 48 MiB each."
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
        self.assertEqual(seen["line"], f"1 new reference file added. 1 duplicate file skipped. 1 file skipped. {TOO_LARGE} 1 file skipped. {UNREADABLE} "
                                       "Add JPG, PNG, WebP or PDF files only.")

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
        second = f"{first} Add JPG, PNG, WebP or PDF files only."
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
            ("type", names(1), good + ', file("notes.txt", { type: "text/plain" })', "Add JPG, PNG, WebP or PDF files only. Code: UNSUPPORTED_MEDIA."),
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
