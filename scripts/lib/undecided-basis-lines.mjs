// Runs the app's own "undecided line" rule on saved quotes, for scripts/count_undecided_confirmed_quotes.py.
//
//   node scripts/lib/undecided-basis-lines.mjs <app.js>    (the quotes come from stdin, the answer goes to stdout)
//
// stdin: a JSON list of {quoteBasis, quoteBasisSections} as saved. stdout: a list of the same length, each entry
// {"readable": false} or {"readable": true, "text_only", "other_heading_lines", "lines": [{"ids", "undecided", "parts"}]}.
// `ids` are the ids the app links Output rows by, `parts` how many lines the app shows for that saved line and
// `undecided` how many of those are undecided (0 for a decided line). `other_heading_lines` counts the lines of a basis
// saved only as text under headings outside the app's six (BASIS_FIELDS): the app shows none of them, so none can be
// decided or matched to Output (PR 580 G2 L5).
//
// The rule is never copied here: its functions are read from the given app.js with everything they use, and run in a
// context with no file, network or process access. A missing function, or a wrong answer on the made-up quotes below,
// stops the run: exit 1 and no output, because a message could hold quote text.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const RULE_FUNCTIONS = [
  "canonicalQuoteBasis", "canonicalQuoteBasisSections", "canonicalQuoteBasisForPersistence",
  "normalizeQuoteBasisSections", "unresolvedConfirmLines", "BASIS_FIELDS",
];
const DECLARATION = /^(?:async )?function ([\w$]+)|^(?:const|let|var) ([\w$]+)/;
// Every word except a property name (after one dot; a word after a spread's three dots counts).
const WORD = /(?<![\w$]|(?<!\.\.)\.)[A-Za-z_$][\w$]*/g;

// The source of one top-level declaration: whole lines from `start` until they parse on their own.
function declarationSource(lines, start) {
  const isFunction = /^(?:async )?function /.test(lines[start]);
  for (let end = start; end < lines.length; end += 1) {
    if (isFunction ? lines[end][0] !== "}" : !lines[end].trimEnd().endsWith(";")) continue;
    const text = lines.slice(start, end + 1).join("\n");
    try {
      new vm.Script(text);
      return text;
    } catch {
      // Not complete yet.
    }
  }
  throw new Error("a declaration has no end");
}

// The rule functions and every top-level declaration they reach, in file order.
function ruleSource(appSource) {
  const lines = appSource.split(/\r?\n/);
  const places = new Map();
  lines.forEach((line, index) => {
    const match = DECLARATION.exec(line);
    if (match) places.set(match[1] || match[2], index);
  });
  const found = new Map();
  const queue = [...RULE_FUNCTIONS];
  while (queue.length) {
    const name = queue.pop();
    if (found.has(name) || name === "state") continue; // The app's page state: each quote brings its own.
    if (!places.has(name)) throw new Error("app.js does not hold the rule");
    const text = declarationSource(lines, places.get(name));
    found.set(name, text);
    for (const [word] of text.matchAll(WORD)) if (places.has(word)) queue.push(word);
  }
  return [...found].sort(([a], [b]) => places.get(a) - places.get(b)).map(([, text]) => text).join("\n");
}

// Runs inside the context, beside the app's functions.
function readQuotes(input) {
  const readQuote = (saved) => {
    // As the app opens a saved quote (applyQuoteSessionSnapshot): it throws on a basis the app cannot open.
    const sections = Array.isArray(saved.quoteBasisSections) && saved.quoteBasisSections.length
      ? canonicalQuoteBasisSections(saved.quoteBasisSections) : [];
    const basis = canonicalQuoteBasisForPersistence(canonicalQuoteBasis(saved.quoteBasis || {}), sections);
    state = { quoteBasis: basis, quoteBasisSections: sections };
    const textOnly = !sections.length;
    // Text under any other heading, read line by line as the app reads its own six headings.
    const shown = new Set(BASIS_FIELDS.map(([key]) => key));
    const otherHeadings = textOnly ? Object.keys(basis).filter((key) => !shown.has(key)) : [];
    const otherHeadingLines = normalizeQuoteBasisSections(otherHeadings.map((key, index) => ({ id: `other-${index + 1}`, title: "Other", text: basis[key] })))
      .reduce((sum, section) => sum + section.lines.length, 0);
    const answer = { readable: true, text_only: textOnly, other_heading_lines: otherHeadingLines };
    // With no line at all the rule answers with one made-up line; basisConfirmBlockReason checks this first too.
    if (!normalizeQuoteBasisSections(textOnly ? basis : sections).length) return { ...answer, lines: [] };
    const total = unresolvedConfirmLines(sections).length;
    if (textOnly) return { ...answer, lines: [{ ids: [], undecided: total, parts: total }] };
    // The rule names no line, so it is asked about one saved line at a time.
    const lines = sections.flatMap((section) => section.lines.flatMap((line) => {
      const single = [{ ...section, lines: [line] }];
      const shown = normalizeQuoteBasisSections(single);
      if (!shown.length) return [];
      const ids = [line.id, line.source_line_item_id].map((id) => String(id || "").trim()).filter(Boolean);
      return [{ ids: [...new Set(ids)], undecided: unresolvedConfirmLines(single).length, parts: shown[0].lines.length }];
    }));
    if (lines.reduce((sum, line) => sum + line.undecided, 0) !== total) throw new RangeError("the rule does not add up");
    return { ...answer, lines };
  };
  return JSON.stringify(JSON.parse(input).map((saved) => {
    try {
      return readQuote(saved);
    } catch (error) {
      // The app refuses a damaged basis with a TypeError. Anything else is not the quote's fault.
      if (error instanceof TypeError) return { readable: false };
      throw error;
    }
  }));
}

const CHECK_QUOTES = [
  {
    quoteBasisSections: [{
      title: "Check",
      lines: [
        { id: "included", tag: "Include", text: "Made-up wall" },
        { id: "undecided", tag: "Confirm", text: "Made-up door" },
        { id: "typed", tag: "Custom", text: "Made-up counter" },
        { id: "typed-confirmed", tag: "Custom", text: "Made-up lamp", custom_confirmed: true },
      ],
    }],
  },
  { quoteBasis: {}, quoteBasisSections: [] },
];
const CHECK_ANSWER = JSON.stringify([["undecided", "typed"], []]);

try {
  const context = vm.createContext(Object.create(null), { codeGeneration: { strings: false, wasm: false } });
  vm.runInContext(`var state = {};\n${ruleSource(readFileSync(process.argv[2], "utf8"))}\n${readQuotes}`, context);
  const ask = (input) => {
    context.input = input;
    return vm.runInContext("readQuotes(input)", context);
  };
  const checked = JSON.parse(ask(JSON.stringify(CHECK_QUOTES)))
    .map((quote) => quote.lines?.filter((line) => line.undecided).map((line) => line.ids[0]));
  if (JSON.stringify(checked) !== CHECK_ANSWER) throw new Error("the rule gives a wrong answer");
  process.stdout.write(ask(readFileSync(0, "utf8")));
} catch {
  process.exitCode = 1;
}
