import { expect, test } from "bun:test";
import { run, runLines } from "./process";

test("streamed progress survives UTF-8 and newline boundaries through process exit", async () => {
  const stdout: string[] = [];
  const stderr: string[] = [];
  const code = await runLines(process.execPath, ["-e", `
    const bytes = Buffer.from("進捗\\r\\nfinished");
    process.stdout.write(bytes.subarray(0, 1));
    await Bun.sleep(10);
    process.stdout.write(bytes.subarray(1));
    process.stderr.write("diagnostic");
    process.exitCode = 7;
  `], line => stdout.push(line), line => stderr.push(line));
  expect(code).toBe(7);
  expect(stdout).toEqual(["進捗", "finished"]);
  expect(stderr).toEqual(["diagnostic"]);
});

test("queries time out and report a diagnostic", async () => {
  await expect(run(process.execPath, ["-e", "await Bun.sleep(60000)"], { timeoutMs: 30 }))
    .rejects.toThrow("timed out");
});
