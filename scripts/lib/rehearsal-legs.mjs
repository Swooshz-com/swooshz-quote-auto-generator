// What the rehearsal check runs, and how CI shares it between its legs (scripts/rehearsal-check-tests.mjs).
// Seconds are each part's slowest over about ten recent green CI runs: docs/testing-plan.md, CI layout and time budgets.
// The database walk's 380 s is worked out, not measured: it took 354 to 421 s beside another walk. CI measures it alone first.

// Each walk has its own server, folders and browser, and only the database one uses PostgreSQL.
export const WALKS_AT_ONCE = 2;
export const WALK_FILE = "tests/test_rehearsal_check.mjs";
export const walks = { file: 252, database: 380, "view-only": 292 };
export const files = { "tests/test_live_e2e.mjs": 4, "tests/test_live_feature_run.mjs": 129, "tests/test_live_feature_run_app.mjs": 227 };

const everything = { walks: Object.keys(walks), files: Object.keys(files) };
// The database walk is the longest, so it has a leg to itself.
const legs = [
  { walks: ["database"], files: [] },
  { walks: ["file", "view-only"], files: everything.files },
];

// The files of a leg run side by side, and its walks WALKS_AT_ONCE at a time, each in the first free place.
function plannedSeconds(leg) {
  const places = Array(WALKS_AT_ONCE).fill(0);
  for (const name of leg.walks) places[places.indexOf(Math.min(...places))] += walks[name];
  return Math.max(...places, ...leg.files.map((name) => files[name]));
}

// One leg of the CI job, or everything when neither is given. A number of legs other than the plan's is refused.
export function chooseLeg(shard, of) {
  let leg = everything;
  if (shard !== undefined || of !== undefined) {
    leg = legs[Number(shard) - 1];
    if (!/^[1-9]$/.test(shard ?? "") || of !== String(legs.length) || !leg) {
      throw new Error(`--shard <n> --of ${legs.length} needs a leg from 1 to ${legs.length}`);
    }
  }
  return { walk_file: WALK_FILE, ...leg, seconds: plannedSeconds(leg) };
}

// The walks named in SQAG_REHEARSAL_WALKS, or all of them when it is not set (the test file run by hand).
export function chosenWalks(names) {
  if (names === undefined) return everything.walks;
  const chosen = names.split(",");
  const unknown = chosen.filter((name) => !Object.hasOwn(walks, name));
  if (unknown.length) throw new Error(`SQAG_REHEARSAL_WALKS names no such walk: ${JSON.stringify(unknown)}`);
  return chosen;
}
