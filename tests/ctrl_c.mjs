// Starts a script in its own process, for a test to press Ctrl+C in it: { child, ctrlC }.
// Windows cannot send that signal to one program alone, so there the script is told by message and raises it itself, as
// Node does for a real one. The browsers of a script then do not get it. On Linux they do not get a real one either.
import { spawn } from "node:child_process";

const LISTEN = `process.on("message", () => process.emit("SIGINT", "SIGINT")); process.channel.unref();`;

export function startForCtrlC(args, { stdio = "pipe", ...options }) {
  const windows = process.platform === "win32";
  const child = spawn(process.execPath, [...(windows ? ["--import", `data:text/javascript,${encodeURIComponent(LISTEN)}`] : []), ...args],
    { ...options, windowsHide: true, stdio: [stdio, stdio, stdio, ...(windows ? ["ipc"] : [])] });
  return { child, ctrlC: () => (windows ? child.send("Ctrl+C") : child.kill("SIGINT")) };
}
