// Choosing a source: the folder browser and Tab completion in the path prompt.
import { keymap, type Signal, signal } from "nsh";
import { run } from "process";
import { resolvePath } from "./commands";
import type { AppEnvironment } from "./environment";

export type FolderEntry = { name: string; folder: boolean };

async function listSources(path: string): Promise<{ directory: string; parent: string; entries: FolderEntry[] }> {
  const result = await run("corpora", ["tui-list-sources", "--", path], { timeoutMs: 10000 });
  if (result.code !== 0) throw new Error(result.stderr.trim() || "Cannot open this folder.");
  return JSON.parse(result.stdout);
}

export const pageSize = 8;

export function createPaths(env: AppEnvironment, source: Signal<string>, pickSource: (value: string) => void) {
  const pickerOpen = signal(false);
  const directory = signal("");
  const parentDirectory = signal("");
  const entries = signal<FolderEntry[]>([]);
  const prefix = signal("");
  const page = signal(0);
  const pickerMessage = signal("");
  const loadingFolder = signal(false);
  const matches = () => entries().filter(entry => entry.name.toLowerCase().includes(prefix().toLowerCase()));
  let listing = 0;

  const suggestions = signal<FolderEntry[]>([]);
  const highlighted = signal(0);
  let completionRequest = 0;
  let removeCompletionKeys: (() => void) | undefined;
  let cachedDirectory: { path: string; listing: ReturnType<typeof listSources> } | undefined;

  function dismissCompletion() {
    ++completionRequest;
    removeCompletionKeys?.();
    removeCompletionKeys = undefined;
    suggestions.set([]);
  }

  /** The prompt lost focus: the folder may change before it is back. */
  function leavePath() {
    dismissCompletion();
    cachedDirectory = undefined;
  }

  function completePath() {
    const entry = suggestions()[highlighted()];
    if (!entry) return;
    const value = source();
    const base = value.slice(0, value.lastIndexOf("/") + 1);
    const completed = base + entry.name + (entry.folder ? "/" : "");
    editPath(completed, entry.folder);
  }

  async function editPath(value: string, suggest = true) {
    pickSource(value);
    dismissCompletion();
    pickerOpen.set(false);
    if (!value || !suggest) return;
    const request = completionRequest;
    const slash = value.lastIndexOf("/");
    const base = value.slice(0, slash + 1);
    const typed = value.slice(slash + 1).toLowerCase();
    const path = resolvePath(base || ".", env);
    if (cachedDirectory?.path !== path) cachedDirectory = { path, listing: listSources(path) };
    const cached = cachedDirectory;
    try {
      const data = await cached.listing;
      if (request !== completionRequest) return;
      const found = data.entries.filter(entry => entry.name.toLowerCase().startsWith(typed)
        && (entry.folder || entry.name !== value.slice(slash + 1)));
      if (!found.length) return;
      highlighted.set(0);
      suggestions.set(found);
      const move = (step: number) => highlighted.set((highlighted() + step + found.length) % found.length);
      removeCompletionKeys = keymap.bind({
        up: () => move(-1), down: () => move(1), tab: completePath, escape: dismissCompletion,
      }, { when: "always", forFocus: true, overFocused: true });
    } catch {
      if (cachedDirectory === cached) cachedDirectory = undefined;
    }
  }

  async function visitFolder(path: string) {
    const request = ++listing;
    loadingFolder.set(true);
    pickerMessage.set("");
    try {
      const data = await listSources(path);
      if (request !== listing) return;
      entries.set(data.entries);
      directory.set(data.directory);
      parentDirectory.set(data.parent);
      prefix.set("");
      page.set(0);
    } catch (error) {
      if (request === listing) pickerMessage.set(String((error as Error).message));
    } finally {
      if (request === listing) loadingFolder.set(false);
    }
  }

  function openPicker() {
    dismissCompletion();
    pickerOpen.set(true);
    visitFolder(directory() || env.cwd || ".");
  }
  function togglePath() {
    if (pickerOpen()) { pickerOpen.set(false); return; }
    openPicker();
  }
  function choosePath(path: string) {
    pickSource(path);
    pickerOpen.set(false);
  }

  return {
    pickerOpen, directory, parentDirectory, prefix, page, pickerMessage, loadingFolder, matches,
    suggestions, highlighted,
    dismissCompletion, leavePath, editPath, visitFolder, togglePath, choosePath,
  };
}

export type Paths = ReturnType<typeof createPaths>;
