// The result of a live feature run: every line of docs/internal-uat.md, for each role and width the line is for. A line no step
// covered says NOT RUN and why, and one the run did only in part says PART and what is left; neither counts as a pass.
import fs from "node:fs/promises";

const SEATS = { A: ["admin"], S: ["staff"], B: ["admin", "staff"] };
const ROLES = { admin: "A", staff: "S" };
const WORST = ["FAIL", "NOT RUN", "PART", "PASS"];

export class ChecklistError extends Error {}

export class Checklist {
  static async read(file) {
    const rows = [];
    for (const text of (await fs.readFile(file, "utf8")).split("\n")) {
      const line = /^\| ([A-Z]{2,3}-\d{2}) \|/.exec(text)?.[1];
      const [who, widths] = text.split(/(?<!\\)\|/).slice(4, 6).map((cell) => cell.trim());
      // The example row under "Results" has no Who column.
      if (line && SEATS[who]) rows.push(...SEATS[who].flatMap((seat) => [...widths].map((width) => ({ line, seat, width, steps: [] }))));
    }
    if (!rows.length) throw new ChecklistError("the checklist has no lines");
    return new Checklist(rows);
  }

  constructor(rows) { this.rows = rows; }

  get lines() { return new Set(this.rows.map((row) => row.line)); }

  // The run's browser has the desktop width, so its steps are for that row of a line alone.
  #find(line, seat) { return this.rows.find((row) => row.line === line && row.seat === seat && row.width === "D"); }

  // Before anything is sent: a step may only report on a line and role the checklist has.
  requireKnown(steps) {
    for (const step of steps) {
      const seats = step.seat === "each" ? ["admin", "staff"] : [step.seat];
      for (const line of step.lines) {
        if (!seats.every((seat) => this.#find(line, seat))) throw new ChecklistError(`the step "${step.name}" is for ${line} as ${step.seat}, which is not in the checklist`);
      }
    }
  }

  // result: PASS, FAIL or NOT RUN, with seconds, saw (ids, counts, short words of the app) or reason. A step that went well
  // is a PASS of its line only when the run leaves out nothing of it and says what was seen; else the line is PART.
  // leftOut: what this run left out of a line, as { line: words }, because of how the app is set up: skips of this run only.
  // Returns the worst of what its lines now say.
  record(step, seat, { result, leftOut = {}, ...rest }) {
    if (!["FAIL", "NOT RUN", "PASS"].includes(result)) throw new ChecklistError(`${result} is not a result`);
    const given = step.lines.map((line) => {
      const skips = typeof step.skips === "string" ? step.skips : step.skips?.[line];
      const left = result === "NOT RUN" ? "" : [skips, leftOut[line], result === "PASS" && !Object.keys(rest.saw ?? {}).length ? "a record of what was seen" : ""].filter(Boolean).join("; ");
      const mine = result === "PASS" && left ? "PART" : result;
      this.#find(line, seat).steps.push({ step: step.name, result: mine, ...rest, ...(left ? { not_covered: left } : {}) });
      return mine;
    });
    return WORST.find((worst) => given.includes(worst));
  }

  // What only the end of the run shows to be left out of a line. Its passes, of either role, are then PART.
  leaveOut(line, words) {
    for (const given of this.rows.filter((row) => row.line === line).flatMap(({ steps }) => steps)) {
      if (given.result === "PASS") given.result = "PART";
      if (given.result !== "NOT RUN") given.not_covered = [given.not_covered, words].filter(Boolean).join("; ");
    }
  }

  // One row per line, role and width. Several steps on one line: the worst of them counts.
  results(noStaff) {
    return this.rows.map(({ line, seat, width, steps }) => {
      if (steps.length) return { line, role: ROLES[seat], width, result: WORST.find((result) => steps.some((step) => step.result === result)), steps };
      const reason = seat === "staff" && noStaff ? noStaff : width === "M" ? "the run has the desktop width only" : "no step of this run covers it";
      return { line, role: ROLES[seat], width, result: "NOT RUN", steps: [{ result: "NOT RUN", reason }] };
    });
  }

  // The table docs/internal-uat.md asks for.
  static table(results) {
    const cell = (text) => String(text).replace(/[|\r\n]+/g, " ");
    const saw = ({ step, reason, saw: seen, not_covered: left }) => [step, reason, seen && JSON.stringify(seen).replace(/[{}"]/g, ""), left && `not covered: ${left}`].filter(Boolean).join("; ");
    return ["| Line | Role | Width | Result | Saw (ids, counts, short text) |", "| --- | --- | --- | --- | --- |",
      ...results.map((row) => `| ${row.line} | ${row.role} | ${row.width} | ${row.result} | ${cell(row.steps.map(saw).join(" / "))} |`)].join("\n") + "\n";
  }
}
