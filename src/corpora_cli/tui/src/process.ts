// Consume both pipes concurrently. A process can exit before its final JSON
// event has been read, so callers await the drains as well as the exit code.
import process from "node:process";

function start(command: string, args: string[]) {
  const child = Bun.spawn([command, ...args], {
    stdin: "ignore", stdout: "pipe", stderr: "pipe",
  });
  const interrupt = () => { child.kill("SIGINT"); };
  process.once("exit", interrupt);
  void child.exited.finally(() => process.off("exit", interrupt));
  return child;
}

export async function run(command: string, args: string[], options: { timeoutMs: number }) {
  const child = start(command, args);
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; child.kill("SIGKILL"); }, options.timeoutMs);
  try {
    const [stdout, stderr, code] = await Promise.all([
      new Response(child.stdout).text(), new Response(child.stderr).text(), child.exited,
    ]);
    if (timedOut) throw new Error(`${command} timed out after ${options.timeoutMs / 1000}s.`);
    return { stdout, stderr, code };
  } finally { clearTimeout(timer); }
}

async function readLines(stream: ReadableStream<Uint8Array>, emit: (line: string) => void) {
  const decoder = new TextDecoder();
  const reader = stream.getReader();
  let pending = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (pending + decoder.decode(value, { stream: true })).split("\n");
      pending = lines.pop()!;
      for (const line of lines) emit(line.replace(/\r$/, ""));
    }
    pending += decoder.decode();
    if (pending) emit(pending.replace(/\r$/, ""));
  } finally {
    reader.releaseLock();
  }
}

export async function runLines(command: string, args: string[], stdout: (line: string) => void, stderr: (line: string) => void) {
  const child = start(command, args);
  const [code] = await Promise.all([
    child.exited, readLines(child.stdout, stdout), readLines(child.stderr, stderr),
  ]);
  return code;
}
