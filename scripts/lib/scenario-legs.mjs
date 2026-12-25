// Deals scenarios to CI legs that run side by side, as scripts/ci_test_shard.py deals test files: longest first, each
// into the lightest leg, and then evened out by whole scenarios. `seconds` maps a scenario to its slowest measured CI time; `first` is what leg 1 runs besides.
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
  while (evenOut(legs, seconds));
  if (legs.some((leg) => !leg.scenarios.length)) throw new Error(of + " legs leave a leg with no scenario; use fewer legs");
  return legs;
}

// Moves one scenario out of the longest leg, or changes it for a shorter one, where that shortens the longer of the two
// legs the most. Returns false when nothing does.
function evenOut(legs, seconds) {
  const longest = legs.reduce((most, leg) => (leg.seconds > most.seconds ? leg : most));
  let best = { longer: longest.seconds };
  for (const leg of legs) {
    if (leg === longest) continue;
    for (const given of longest.scenarios) {
      for (const taken of [undefined, ...leg.scenarios]) {
        const moved = seconds[given] - (seconds[taken] ?? 0);
        const longer = Math.max(longest.seconds - moved, leg.seconds + moved);
        if (longer < best.longer) best = { longer, leg, given, taken, moved };
      }
    }
  }
  if (!best.leg) return false;
  longest.scenarios = [...longest.scenarios.filter((name) => name !== best.given), ...(best.taken === undefined ? [] : [best.taken])];
  best.leg.scenarios = [...best.leg.scenarios.filter((name) => name !== best.taken), best.given];
  longest.seconds -= best.moved;
  best.leg.seconds += best.moved;
  return true;
}
