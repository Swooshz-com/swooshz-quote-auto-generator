// Ctrl+C for a check that has something to put right or to say before it ends. The first one only tells it to stop, and it
// ends by its own clean-up; a second one ends it at once. A browser it starts needs handleSIGINT: false: else Playwright
// closes that browser at the first one and ends the whole program.
export function onCtrlC(stop) {
  let pressed = false;
  const press = () => {
    if (pressed) process.exit(130);
    pressed = true;
    stop();
  };
  process.on("SIGINT", press);
  return () => process.off("SIGINT", press);
}
