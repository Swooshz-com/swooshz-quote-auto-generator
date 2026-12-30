'use strict';

// The wait step of a required check that runs after other CI jobs. It exits 0 only when every job
// the check waits for succeeded and every job in the named set is among them, reading the results
// GitHub passes in TEST_LEGS (`${{ toJSON(needs) }}`). A failed, skipped or cancelled job, or one
// dropped from the check's `needs`, makes it fail, so a required check never passes after a job it
// waits for did not. Each such check runs with `if: ${{ always() }}`, so a cancelled run fails it
// here instead of skipping it (GitHub counts a skipped job as passed).
//
// Why this path and name: Toolkit's governance check (P4 in toolkit-governance-protection.cjs)
// confirms a waiting required check only when its step ends with
// `node repo/scripts/run-tests.cjs --verify-jobs <set>`, and it recognises no other command. This
// file runs no tests. When Toolkit accepts a repository's own wait command, move it to scripts/.
//
// Usage: TEST_LEGS='<needs JSON>' node repo/scripts/run-tests.cjs --verify-jobs <set>
// Exit codes: 0 every job passed; 1 a job did not succeed or is missing; 2 bad usage, an unknown
// set, or TEST_LEGS missing or not the shape GitHub gives.
//
// Each set is named after its job id. Keep it equal to that job's `needs` in
// .github/workflows/ci.yml; tests/test_ci_coverage_matrix.py checks that they match.

const JOB_SETS = Object.freeze({
  'quote-basis-click-budget': Object.freeze([
    'secret-scan',
    'dependency-audit',
    'quote-basis-click-budget-test',
  ]),
  validate: Object.freeze([
    'nixpacks-contract',
    'quotation-api-spec',
    'blender-helper',
    'uat-checklist-controls',
    'validate-checks',
    'validate-flows',
    'validate-python',
    'validate-rehearsal',
  ]),
});

const USAGE = 'Usage: node repo/scripts/run-tests.cjs --verify-jobs <set>';

function readLegs(text) {
  if (typeof text !== 'string' || !text.trim()) return { error: 'TEST_LEGS is not set; pass it as ${{ toJSON(needs) }}.' };
  let legs;
  try { legs = JSON.parse(text); } catch { return { error: 'TEST_LEGS is not valid JSON.' }; }
  if (!legs || typeof legs !== 'object' || Array.isArray(legs)) return { error: 'TEST_LEGS is not a JSON object of jobs.' };
  for (const [job, leg] of Object.entries(legs)) {
    if (!leg || typeof leg !== 'object' || typeof leg.result !== 'string') return { error: `TEST_LEGS has no result for ${job}.` };
  }
  return { legs };
}

// Problems that make the check fail: each job in the set that is missing, then each job (in the set
// or not) that did not succeed.
function jobProblems(legs, required) {
  const problems = required.filter((job) => !Object.prototype.hasOwnProperty.call(legs, job)).map((job) => `${job} is not among the jobs this check waits for`);
  for (const [job, leg] of Object.entries(legs)) {
    if (leg.result !== 'success') problems.push(`${job} ended as ${leg.result}`);
  }
  return problems;
}

function main(argv, env, out, err) {
  if (argv.length !== 2 || argv[0] !== '--verify-jobs') { err.write(`${USAGE}\n`); return 2; }
  const set = argv[1];
  if (!Object.prototype.hasOwnProperty.call(JOB_SETS, set)) {
    err.write(`Unknown set "${set}"; known sets: ${Object.keys(JOB_SETS).join(', ')}.\n`);
    return 2;
  }
  const { legs, error } = readLegs(env.TEST_LEGS);
  if (error) { err.write(`${error}\n`); return 2; }
  for (const [job, leg] of Object.entries(legs)) out.write(`${job}: ${leg.result}\n`);
  const problems = jobProblems(legs, JOB_SETS[set]);
  if (problems.length) {
    err.write(`The ${set} check cannot pass because:\n- ${problems.join('\n- ')}\n`);
    return 1;
  }
  out.write(`Every job the ${set} check waits for passed.\n`);
  return 0;
}

if (require.main === module) process.exitCode = main(process.argv.slice(2), process.env, process.stdout, process.stderr);

module.exports = { JOB_SETS, main };
