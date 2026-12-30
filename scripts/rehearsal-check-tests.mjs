// Runs the tests of the rehearsal check and of the feature run on live, all of them or one CI leg.
//   npm run playwright:rehearsal-check                          everything
//   npm run playwright:rehearsal-check -- --shard 1 --of 2      one leg
//   ... --list                                                  print what would run, start nothing
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { chooseLeg } from "./lib/rehearsal-legs.mjs";

const { values: args } = parseArgs({ options: { list: { type: "boolean" }, shard: { type: "string" }, of: { type: "string" } } });
const leg = chooseLeg(args.shard, args.of);
console.log(JSON.stringify(leg));
if (!args.list) {
  const { status, error } = spawnSync(process.execPath, ["--test", leg.walk_file, ...leg.files], {
    cwd: path.resolve(path.dirname(fileURLToPath(import.meta.url)), ".."),
    env: { ...process.env, SQAG_REHEARSAL_WALKS: leg.walks.join(",") },
    stdio: "inherit",
  });
  if (error) throw error;
  // A run stopped by a signal has no status, and is a failure.
  process.exitCode = status ?? 1;
}
