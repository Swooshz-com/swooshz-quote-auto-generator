// What the rehearsal check runs, and how CI shares it between its legs (scripts/rehearsal-check-tests.mjs).
// Seconds are each part's slowest over the ten newest green CI runs of these two legs, 51759228347 to 51812929118 (25 Dec 2026):
// docs/testing-plan.md, CI layout and time budgets. Those of the whole feature run and of the feature run's small tests are
// each the slower of two, from run 53045155806 (1 Jan 2027); that of the file walk, which does more
// since, is from run 52671243784 (30 Dec 2026). That of the 3D cases is their 136 in run 53092660775 (1 Jan 2027) and nine
// more, a guess until CI has run it, for the second Enter and the slow helper they also try since. The stopped runs' is their 204
// in run 53262792214 (2 Jan 2027) and 90 more, a guess until CI has run it, for the four that end on a lost app, another default
// template, a save never answered and a result that cannot be written.

// Each walk has its own server, folders and browser, and only the database one uses PostgreSQL.
export const WALKS_AT_ONCE = 2;
export const WALK_FILE = "tests/test_rehearsal_check.mjs";
export const walks = { file: 269, database: 369, "view-only": 328 };
export const files = { "tests/test_live_e2e.mjs": 2, "tests/test_live_feature_run.mjs": 134, "tests/test_live_feature_run_app.mjs": 339,
  "tests/test_live_feature_run_stops.mjs": 294, "tests/test_rehearsal_design_file.mjs": 145 };

const everything = { walks: Object.keys(walks), files: Object.keys(files) };
// The two longest parts, the database walk and the whole feature run, share a leg, so that nothing else slows them down.
const WHOLE_RUN = "tests/test_live_feature_run_app.mjs";
const legs = [
  { walks: ["database"], files: [WHOLE_RUN] },
  { walks: ["file", "view-only"], files: everything.files.filter((name) => name !== WHOLE_RUN) },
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
