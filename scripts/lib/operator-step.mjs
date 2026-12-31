// A step of a check that the person or agent running it does, such as stopping a helper on the server. The check says what to
// do and waits for Enter, or for a file when it runs without a keyboard. It never does the step itself.
import fs from "node:fs/promises";
import readline from "node:readline";

export class OperatorError extends Error {}

const there = (file) => fs.access(file).then(() => true, () => false);

export class OperatorSteps {
  // prefix: the files that stand for Enter are <prefix>.<step>.
  constructor(prefix, { input = process.stdin, say = (words) => console.error(words), limitMs = 60 * 60 * 1000 } = {}) {
    Object.assign(this, { prefix, input, say, limitMs });
  }

  file(step) { return `${this.prefix}.${step}`; }

  // Before anything is sent: a file left by an earlier run would answer for a step nobody did.
  async requireUnanswered(steps) {
    for (const step of steps) {
      if (await there(this.file(step))) throw new OperatorError(`${this.file(step)} is there already, from an earlier run: take it away, or give another --result`);
    }
  }

  async wait(step, words) {
    this.say(`${words}\nThen press Enter, or make the file ${this.file(step)}`);
    // The end of the input is no Enter: a run without a keyboard has it at once.
    const lines = readline.createInterface({ input: this.input });
    let pressed = false;
    lines.once("line", () => { pressed = true; });
    const until = Date.now() + this.limitMs;
    try {
      while (!pressed && !(await there(this.file(step)))) {
        if (Date.now() > until) throw new Error(`Nobody said within ${this.limitMs / 60000} minutes that this was done: ${words}`);
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
    } finally {
      lines.close();
    }
    return { said_by: pressed ? "Enter" : "file" };
  }
}
