// The owner's OK for one live feature run, and the release it is for. The controller writes the OK file from the
// owner's recorded answer (docs/internal-uat-coolify-deploy.md, step 8.2); this reader checks it against the GitHub
// comment that records it. Nothing here writes an OK, and no option of the run stands in for one.
// It proves that an OK was recorded and fits this release, host and time. It cannot prove who typed it.
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";
import { AI_CAP_MAX_USD } from "./ai-budget.mjs";

export const OK_SCHEMA = "sqag-live-run-ok/v1";
export const OK_WORD = "LIVE-RUN-OK";
export const OK_ROLES = "admin+staff";
// The role the server must report for each sign-in: the saved admin sign-in and the test staff sign-in.
export const SEAT_ROLES = Object.freeze({ admin: "admin", staff: "operator" });
const REPOSITORY = "Swooshz-com/swooshz-quote-auto-generator";
const MAX_VALID_MS = 24 * 60 * 60 * 1000;
const KEYS = ["schema", "record", "release_commit", "host", "roles", "ai_cap_usd", "high_quality", "expires_at"];
const AUTHORS = new Set(["OWNER", "MEMBER", "COLLABORATOR"]);
// A test app's host holds its server's address, which a comment must not show. An address can be written in many ways, but
// never in plain words: every part of a host with a digit in it, and eight hex letters, whole or in pairs, are said as
// "server-ip", and only the private OK file has the rest. A port stays, so that two apps on one server still differ.
const SERVER = "server-ip";
const HEX_LETTERS = /(^|[.-])(?:[a-f]{2}[.-]?){4}(?=[.-]|$)/g;
function publicHost(host) {
  const [, name, port] = /^(.*?)((?::[0-9]+)?)$/s.exec(host);
  const said = name.replace(HEX_LETTERS, `$1${SERVER}`).split(".").map((part) => (/[0-9]/.test(part) ? SERVER : part));
  return said.filter((part, at) => part !== SERVER || said[at - 1] !== SERVER).join(".") + port;
}
const LINE = /^LIVE-RUN-OK v1 release=([0-9a-f]{40}) host=([a-z0-9.-]{1,253}(?::[0-9]{1,5})?) roles=([a-z+]+) ai_cap_usd=([0-9.]{1,4}) high_quality=(yes|no) expires=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)$/;

export class OkError extends Error {}

const refuse = (message) => { throw new OkError(`no OK for this run: ${message}`); };

// Exactly one way to write each moment, so "2026-02-31" or a missing second is refused instead of being moved.
function moment(text, what) {
  const at = typeof text === "string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(text) ? new Date(text) : null;
  if (!at || Number.isNaN(at.getTime()) || at.toISOString().replace(".000Z", "Z") !== text) refuse(`${what} is not a time like 2026-12-31T23:59:59Z`);
  return at.getTime();
}

// Exactly one fixed line, alone on its line with an empty line (or nothing) above it, in plain characters. The word anywhere else in the comment, in any
// case, or anything that is not that one form, is refused: a person reads the comment before it is fixed by hand.
export function readOkLine(body) {
  if (typeof body !== "string" || body.length > 70000) refuse("the recorded comment cannot be read");
  // GitHub stores a comment typed in the browser with CR LF line ends; a CR anywhere else is not a line end.
  const lines = body.replace(/\r\n/g, "\n").split("\n");
  const plain = body.normalize("NFKC").replace(/[^\x21-\x7e]+/g, "").toUpperCase();
  const said = plain.replace(/[^A-Z]/g, "").split("LIVERUNOK").length - 1;
  const found = lines.filter((line) => line.includes(OK_WORD));
  if (said !== 1 || found.length !== 1) refuse(`the recorded comment must say ${OK_WORD} exactly once, on its own line`);
  if (/[^\n\x20-\x7e]/.test(found[0])) refuse("the fixed line has a character that is not plain text");
  const match = LINE.exec(found[0]);
  if (!match) refuse("the fixed line is not in the one form that is accepted");
  const at = lines.indexOf(found[0]);
  // Text directly above it can make GitHub show it as part of that text: a quote, a table, a list.
  if (at > 0 && lines[at - 1] !== "") refuse("the fixed line needs an empty line above it");
  if (hidden(lines, at)) refuse("the fixed line is inside a comment, a quote or a code block");
  const [, release, host, roles, cap, quality, expires] = match;
  if (publicHost(host) !== host) refuse(`the fixed line shows an address or a number in its host: write ${SERVER} there, and edit the comment, which is public`);
  if (String(Number(cap)) !== cap) refuse("ai_cap_usd is not a plain number");
  return { release, host, roles, aiCapUsd: Number(cap), highQuality: quality === "yes", expires };
}

// Text a person reading the comment on GitHub would not see as a line of it.
function hidden(lines, at) {
  const before = lines.slice(0, at).join("\n");
  return lines.some((line) => /<[!?/a-z]/i.test(line)) || /^ {0,3}(`{3,}|~{3,})/m.test(before);
}

export async function readRecordedComment(id) {
  try {
    const { stdout } = await promisify(execFile)("gh", ["api", `repos/${REPOSITORY}/issues/comments/${id}`], { windowsHide: true, maxBuffer: 8 * 1024 * 1024, timeout: 60000 });
    return JSON.parse(stdout);
  } catch {
    return refuse("the recorded comment could not be read from GitHub; try again later");
  }
}

export class ReleaseOk {
  static async read(file, { readComment = readRecordedComment, now = Date.now() } = {}) {
    let ok;
    try {
      ok = JSON.parse(await fs.readFile(file, "utf8"));
    } catch {
      refuse("the OK file is missing or cannot be read");
    }
    if (!ok || typeof ok !== "object" || Array.isArray(ok) || ok.schema !== OK_SCHEMA) refuse(`the OK file is not ${OK_SCHEMA}`);
    if (Object.keys(ok).some((key) => !KEYS.includes(key))) refuse("the OK file has a field that is not known");
    const { record, release_commit: release, host, roles, ai_cap_usd: cap = 0, high_quality: highQuality, expires_at: expires } = ok;
    if (typeof record !== "string" || !/^[1-9]\d{0,19}$/.test(record)) refuse("record is not a GitHub comment id");
    if (roles !== OK_ROLES) refuse(`roles must be ${OK_ROLES}`);
    if (typeof highQuality !== "boolean") refuse("high_quality must be true or false");
    if (typeof cap !== "number" || !(cap >= 0) || cap > AI_CAP_MAX_USD) refuse(`ai_cap_usd must be from 0 to ${AI_CAP_MAX_USD}`);
    const comment = await readComment(record);
    if (String(comment?.id) !== record || !AUTHORS.has(comment.author_association)) refuse("the recorded comment is not one by the repository's own people");
    const said = readOkLine(comment.body);
    if (typeof host !== "string") refuse("host is not an address");
    const differs = Object.entries({ release, host: publicHost(host), roles, aiCapUsd: cap, highQuality, expires }).find(([key, value]) => said[key] !== value);
    if (differs) refuse(`the OK file and the recorded comment differ (${differs[0]})`);
    const ends = moment(expires, "the expiry");
    if (ends <= now) refuse("it has expired");
    if (ends - moment(comment.created_at, "the comment's time") > MAX_VALID_MS) refuse("it is valid for more than 24 hours after it was recorded");
    return new ReleaseOk({ record, release, host, aiCapUsd: cap, highQuality, ends });
  }

  constructor({ record, release, host, aiCapUsd, highQuality, ends }) {
    Object.assign(this, { record, release, host, aiCapUsd, highQuality, ends });
    Object.freeze(this);
  }

  get paidAi() { return this.aiCapUsd > 0; }
}

// What git knows about this copy: the page file the release serves, whether this copy of the guard is the reviewed one,
// and the one checkout that all its worktrees share.
export class ReleaseFiles {
  constructor(root, { git } = {}) {
    this.git = git ?? (async (args) => (await promisify(execFile)("git", args, { cwd: root, windowsHide: true, encoding: "buffer", maxBuffer: 64 * 1024 * 1024 })).stdout);
  }

  async #read(args, what) {
    try {
      return await this.git(args);
    } catch {
      return refuse(`${what} cannot be read from git (fetch origin first)`);
    }
  }

  // Where every run on this computer keeps the AI ledgers, whichever worktree it starts from.
  async ledgerFolder() {
    const shared = String(await this.#read(["rev-parse", "--path-format=absolute", "--git-common-dir"], "this repository's folder")).trim();
    return path.join(path.dirname(shared), "_logs", "live-run", "ai-ledgers");
  }

  async appHash(release) {
    const bytes = await this.#read(["show", `${release}:webapp/static/app.js`], "the release's page file");
    return createHash("sha256").update(bytes).digest("hex");
  }

  // Whether the settings the release runs with name its 3D helper.
  async helperIsOn(release) {
    const text = String(await this.#read(["show", `${release}:deploy/internal/release-settings.json`], "the release's settings"));
    try {
      return Boolean(JSON.parse(text).shared?.SQAG_BLENDER_HELPER_URL);
    } catch {
      return refuse("the release's settings cannot be read: they are no JSON"); // Its own error quotes the file.
    }
  }

  // A guard edited by hand until the run passes is the failure of 17 Dec 2026. Every file must be as it is in the
  // release, or every one as it is on main (a later fix that was reviewed and merged).
  async requireReviewed(release, files) {
    const differs = [];
    for (const ref of [release, "origin/main"]) {
      const changed = [];
      for (const file of files) {
        const here = String(await this.#read(["hash-object", `--path=${file}`, file], file)).trim();
        const there = await this.git(["rev-parse", `${ref}:${file}`]).then((out) => String(out).trim(), () => "missing");
        if (here !== there) changed.push(file);
      }
      if (!changed.length) return ref === release ? "release" : "main";
      differs.push(...changed);
    }
    return refuse(`these files differ from the release and from origin/main: ${[...new Set(differs)].join(", ")}`);
  }
}
