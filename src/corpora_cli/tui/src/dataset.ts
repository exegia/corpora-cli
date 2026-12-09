// One helper serves the Core export for the lifetime of the browser.
import { createInterface } from "node:readline";
import { spawn } from "node:child_process";

export type TreeNode = { id: number; label: string; branch: boolean };
export type Detail = { id: number; origin: string; text: string; html: string | null; featureWarning?: string; features: Record<string, unknown> };
export type Page = { rows: TreeNode[]; more: number | null; detail?: Detail; sectionBrowser?: boolean };

export function openDataset(path: string) {
  const child = spawn("corpora", ["tui-dataset", "--", path], { stdio: ["pipe", "pipe", "pipe"] });
  const lines = createInterface({ input: child.stdout });
  const pending: { resolve: (page: Page) => void; reject: (error: Error) => void }[] = [];
  let failure: Error | undefined;
  let stderr = "";
  function stop(error: Error) {
    failure ??= error;
    for (const request of pending.splice(0)) request.reject(failure);
  }
  child.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-2000); });
  child.on("error", stop);
  child.stdin.on("error", stop);
  child.on("close", () => stop(new Error(stderr.trim() || "The dataset reader closed.")));
  lines.on("line", line => {
    try {
      const page = JSON.parse(line);
      if (page.error || !Array.isArray(page.rows)) throw new Error(page.error || "Invalid dataset reply");
      pending.shift()?.resolve(page);
    } catch (error) { stop(error as Error); }
  });
  return {
    read(node: number, offset = 0): Promise<Page> {
      if (failure) return Promise.reject(failure);
      return new Promise((resolve, reject) => {
        pending.push({ resolve, reject });
        child.stdin.write(JSON.stringify({ node, offset }) + "\n");
      });
    },
    close() { child.stdin.end(); },
  };
}
