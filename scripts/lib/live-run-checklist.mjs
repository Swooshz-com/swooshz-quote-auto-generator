// The result of a live feature run: every line of docs/internal-uat.md, for each role the line is for. A line no step
// covered says NOT RUN and why; it is never counted as a pass.
import fs from "node:fs/promises";

const SEATS = { A: ["admin"], S: ["staff"], B: ["admin", "staff"] };
const ROLES = { admin: "A", staff: "S" };
const WORST = ["FAIL", "NOT RUN", "PASS"];

export class ChecklistError extends Error {}

export class Checklist {
  static async read(file) {
    const rows = [];
    for (const text of (await fs.readFile(file, "utf8")).split("\n")) {
      const line = /^\| ([A-Z]{2,3}-\d{2}) \|/.exec(text)?.[1];
      const seats = line && SEATS[text.split(/(?<!\\)\|/)[4]?.trim()];
      // The example row under "Results" has no Who column.
      if (seats) rows.push(...seats.map((seat) => ({ line, seat, steps: [] })));
    }
    if (!rows.length) throw new ChecklistError("the checklist has no lines");
    return new Checklist(rows);
  }

  constructor(rows) { this.rows = rows; }

  get lines() { return new Set(this.rows.map((row) => row.line)); }

  #find(line, seat) { return this.rows.find((row) => row.line === line && row.seat === seat); }

  // Before anything is sent: a step may only report on a line and role the checklist has.
  requireKnown(steps) {
    for (const step of steps) {
      const seats = step.seat === "each" ? ["admin", "staff"] : [step.seat];
      for (const line of step.lines) {
        if (!seats.every((seat) => this.#find(line, seat))) throw new ChecklistError(`the step "${step.name}" is for ${line} as ${step.seat}, which is not in the checklist`);
      }
    }
  }

  // result: PASS, FAIL or NOT RUN, with seconds, saw (ids and counts) or reason.
  record(step, seat, { result, ...rest }) {
    if (!WORST.includes(result)) throw new ChecklistError(`${result} is not a result`);
    for (const line of step.lines) this.#find(line, seat).steps.push({ step: step.name, result, ...rest, ...(step.skips && result !== "NOT RUN" ? { not_covered: step.skips } : {}) });
  }

  // One row per line and role. Several steps on one line: the worst of them counts.
  results(noStaff) {
    return this.rows.map(({ line, seat, steps }) => {
      if (steps.length) return { line, role: ROLES[seat], result: WORST.find((result) => steps.some((step) => step.result === result)), steps };
      return { line, role: ROLES[seat], result: "NOT RUN", steps: [{ result: "NOT RUN", reason: seat === "staff" && noStaff ? noStaff : "no step of this run covers it" }] };
    });
  }

  // The table docs/internal-uat.md asks for.
  static table(results) {
    const cell = (text) => String(text).replace(/[|\r\n]+/g, " ");
    const saw = ({ step, reason, saw: seen, not_covered: left }) => [step, reason, seen && JSON.stringify(seen).replace(/[{}"]/g, ""), left && `not covered: ${left}`].filter(Boolean).join("; ");
    return ["| Line | Role | Width | Result | Saw (ids, counts, short text) |", "| --- | --- | --- | --- | --- |",
      ...results.map((row) => `| ${row.line} | ${row.role} | D | ${row.result} | ${cell(row.steps.map(saw).join(" / "))} |`)].join("\n") + "\n";
  }
}
