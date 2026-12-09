import { expect, test } from "bun:test";
import { createPaths } from "./paths";
import { signal } from "./reactivity";
import { createStore, type HistoryRow } from "./store";

const env = { cwd: "/workspace", home: "/home/user", files: [], version: "test", inRex: true };

test("only supported entries can be selected by path completion", async () => {
  const selected = signal("");
  const paths = createPaths(env, signal(""), selected.set, async () => ({
    directory: "/workspace", parent: "/", entries: [
      { name: "manual.epub", folder: false }, { name: "manuscripts", folder: true },
    ],
  }));
  await paths.editPath("manual.exe");
  expect(selected()).toBe("");
  await paths.editPath("man");
  expect(selected()).toBe("");
  expect(paths.handleCompletionKey("down")).toBe(true);
  expect(paths.highlighted()).toBe(1);
  expect(paths.handleCompletionKey("up")).toBe(true);
  expect(paths.handleCompletionKey("tab")).toBe(true);
  expect(selected()).toBe("manual.epub");
  expect(paths.handleCompletionKey("tab")).toBe(false);
  await paths.editPath("manuscripts");
  expect(selected()).toBe("");
  expect(paths.handleCompletionKey("escape")).toBe(true);
});

test("owner progress and bundle retrieval use the existing CLI protocol", async () => {
  const calls: string[][] = [];
  let release!: () => void;
  const converting = new Promise<void>(resolve => { release = resolve; });
  let row: HistoryRow;
  const store = createStore({
    environment: () => env,
    runLines: async (_command, args, stdout) => {
      calls.push(args);
      stdout(JSON.stringify({ type: "progress", phase: "converting", job_id: "owner-job" }));
      await converting;
      stdout(JSON.stringify({ type: "finished", outcome: "succeeded" }));
      return 0;
    },
    run: async (_command, args) => {
      calls.push(args);
      let result: object;
      if (args[1] === "record") { row = JSON.parse(args[2]); result = { row }; }
      else if (args[1] === "list") result = { rows: [row] };
      else if (args[1] === "lookup") result = { row, status: "succeeded" };
      else if (args[1] === "job") result = { path: args[4], size: 123 };
      else throw new Error("Unexpected args " + args.join(" "));
      return { code: 0, stdout: JSON.stringify(result), stderr: "" };
    },
  });
  store.toggleFile("source.epub");
  store.saveJob.set(true);
  store.convert();
  expect(store.phase()).toBe("converting");
  expect(store.jobId()).toBe("owner-job");
  expect(calls[0]).toEqual(["sidecar", "convert", "/workspace/source.epub", "--output", "/workspace/source-tf", "--save-job"]);
  release();
  await Bun.sleep(0);
  expect(store.screen()).toBe("jobs");
  expect(store.selectedResult()?.job).toBe("owner-job");
  store.checkJob();
  await Bun.sleep(0);
  expect(calls.at(-1)).toEqual(["tui-history", "lookup", "owner-job"]);
  store.archive.set("new.zip");
  store.downloadJob();
  await Bun.sleep(0);
  expect(calls.at(-1)).toEqual(["sidecar", "job", "owner-job", "--output", "/workspace/new.zip"]);
  expect(store.failed()).toBe(false);
});
