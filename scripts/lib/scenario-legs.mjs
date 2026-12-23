// Deals scenarios to CI legs that run side by side, as scripts/ci_test_shard.py deals test files: longest first, each
// into the lightest leg. `seconds` maps a scenario to its slowest measured CI time; `first` is what leg 1 runs besides.
export function planLegs(seconds, of, first = 0) {
  for (const [name, value] of Object.entries(seconds)) {
    if (!(typeof value === "number" && value > 0)) throw new Error(name + " needs its measured seconds, or the CI legs cannot be planned");
  }
  const legs = Array.from({ length: of }, (_, index) => ({ seconds: index ? 0 : first, scenarios: [] }));
  for (const name of Object.keys(seconds).sort((a, b) => seconds[b] - seconds[a] || (a < b ? -1 : 1))) {
    const lightest = legs.reduce((best, leg) => (leg.seconds < best.seconds ? leg : best));
    lightest.scenarios.push(name);
    lightest.seconds += seconds[name];
  }
  if (legs.some((leg) => !leg.scenarios.length)) throw new Error(of + " legs leave a leg with no scenario; use fewer legs");
  return legs;
}
