// What the release's own checks share about 3D files (#447): the made-up .blend they send, how long the app may take to read
// one, what the app says without its 3D helper, and whether the page takes 3D files at all.
import { randomBytes } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const CONVERTER = path.join(root, "webapp", "design_converter.py");
export const MAX_DESIGN_BYTES = 128 * 1024 * 1024; // the app's own limit for a 3D file

export class DesignFileError extends Error {}

// The booth of tests/blender_helper/make_fixtures.py, which every helper build makes as models/booth.blend.
export const MADE_UP_BOOTH = Object.freeze({ width: 6, depth: 3 });
// The sign a running analysis gives while the helper has its file (webapp/server.py, READING_DESIGN_STAGE).
export const READING_STAGE = "reading_3d_file";
// What staff read when the helper does not answer (webapp/model_intake.py, converter_failed).
export const HELPER_DOWN = "The 3D converter could not convert this file right now. Try again later, or send the design package or a .glb export.";
export const NOT_SWITCHED_ON = "3D upload not switched on: not tested";
export const DESIGN_LINE = "UP-02"; // the checklist's line for an upload of every kind of file, a 3D file too

// How long the app waits for its helper to read one file, in ms, from the app's own numbers (webapp/design_converter.py): a
// second number here would go wrong the day that one changes.
export function readingMs(source) {
  const number = (name) => Number(new RegExp(`^${name} = ([0-9]+(?:\\.[0-9]+)?)$`, "m").exec(source)?.[1]);
  const margin = Number(/^DEADLINE_SECONDS = HELPER_PLACES \* HELPER_SECONDS \+ ([0-9]+(?:\.[0-9]+)?)$/m.exec(source)?.[1]);
  const seconds = number("HELPER_PLACES") * number("HELPER_SECONDS") + margin;
  if (!(seconds > 0)) throw new DesignFileError("webapp/design_converter.py no longer says how long a 3D file may take in the way this check reads it");
  return seconds * 1000;
}

// The made-up .blend to send. The app keeps what it read of a file for two hours by the file's contents, so the same file
// again would never reach the helper, and a stopped helper would go unseen. `fresh` gives a file of its own each time:
// Blender does not read past the file's end mark, so some bytes after it change nothing of the booth.
export class DesignFile {
  static async read(file) {
    const [source, content] = await Promise.all([fs.readFile(CONVERTER, "utf8"), fs.readFile(file).catch((error) => {
      throw new DesignFileError(`the 3D file cannot be read (${error.code})`);
    })]);
    return new DesignFile(content, readingMs(source));
  }

  constructor(content, limitMs) {
    if (!content.subarray(0, 7).equals(Buffer.from("BLENDER"))) throw new DesignFileError("the 3D file is not an uncompressed .blend");
    if (content.length >= MAX_DESIGN_BYTES) throw new DesignFileError("the 3D file is larger than the app takes");
    this.content = content;
    this.readingMs = limitMs;
  }

  fresh() {
    return { name: "made-up-booth.blend", mimeType: "application/octet-stream", buffer: Buffer.concat([this.content, randomBytes(16)]) };
  }
}

// Whether Upload takes a .blend: a page that does names it for the file window.
export async function pageTakesDesigns(page) {
  const accept = await page.locator("#imageInput").getAttribute("accept");
  return String(accept || "").toLowerCase().split(",").map((type) => type.trim()).includes(".blend");
}

// What a live feature run knows of 3D files. helperOn: the release's settings name the 3D helper. file: the made-up .blend the
// run was given, or null.
export class RunDesign {
  #sent = false;
  #analysed = false;

  constructor({ helperOn = false, file = null } = {}) { Object.assign(this, { helperOn, file }); }

  // Why this run sends this page no 3D file, or "". Its report says so beside the line, which is then no pass.
  async leftOut(page) {
    if (!await pageTakesDesigns(page)) return `${NOT_SWITCHED_ON} (the page takes no 3D file)`;
    if (!this.helperOn) return `${NOT_SWITCHED_ON} (the release's settings name no 3D helper)`;
    return this.file ? "" : "3D upload not tested: the run was given no 3D file (--design-file)";
  }

  take() {
    this.#sent = true;
    return this.file.fresh();
  }

  // An analysis of a quote with the 3D file starts: how it goes is for the line of that analysis to say.
  analysing() { this.#analysed = true; }

  // At the run's end: why the 3D file counts as not tested though it was sent, or "". Without paid AI, or with its cap used
  // up, no analysis ever reads it.
  get notAnalysed() { return this.#sent && !this.#analysed ? "3D upload not tested: the 3D file was sent, but this run started no analysis of it" : ""; }

  // How much longer than an analysis of pictures one of this run may take: nothing until it sent a 3D file.
  get readingMs() { return this.#sent ? this.file.readingMs : 0; }
}

// What the app says it measured of the made-up booth, or an error when it is not that booth.
export function measuredBooth(model) {
  const booth = model?.sizes_used === true ? model.booth : null;
  const near = (key) => Math.abs(Number(booth?.[key]) - MADE_UP_BOOTH[key]) <= 0.01;
  if (!booth || !near("width") || !near("depth")) {
    throw new Error(`The made-up booth is ${MADE_UP_BOOTH.width} x ${MADE_UP_BOOTH.depth} m, but the analysis says ${booth ? `${booth.width} x ${booth.depth} m` : "no size of it"}.`);
  }
  return { width: booth.width, depth: booth.depth };
}
