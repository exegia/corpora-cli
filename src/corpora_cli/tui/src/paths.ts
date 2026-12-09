// Choosing a source: the folder browser and Tab completion in the path prompt.
import { type Signal, signal } from "./reactivity";
import { run } from "./process";
import { resolvePath } from "./commands";
import type { AppEnvironment } from "./environment";

export type FolderEntry = { name: string; folder: boolean };

export async function listSources(path: string, runCommand = run, corpora = false): Promise<{ directory: string; parent: string; entries: FolderEntry[] }> {
  const result = await runCommand("corpora", ["tui-list-sources", ...(corpora ? ["--corpora"] : []), "--", path], { timeoutMs: 10000 });
  if (result.code !== 0) throw new Error(result.stderr.trim() || "Cannot open this folder.");
  return JSON.parse(result.stdout);
}

export const pageSize = 8;

export function createPaths(env: AppEnvironment, draft: Signal<string>, pickSource: (value: string) => void, list = listSources) {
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
  let cachedDirectory: { path: string; listing: ReturnType<typeof listSources> } | undefined;

  let revision = 0;

  function resetDraft(value: string) {
    ++revision;
    draft.set(value);
    dismissCompletion();
  }

  function dismissCompletion() {
    ++completionRequest;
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
    const value = draft();
    const base = value.slice(0, value.lastIndexOf("/") + 1);
    const completed = base + entry.name + (entry.folder ? "/" : "");
    if (entry.folder) editPath(completed);
    else choosePath(completed);
  }

  async function editPath(value: string) {
    resetDraft(value);
    const edit = revision;
    pickSource("");
    pickerOpen.set(false);
    if (!value) return;
    const request = completionRequest;
    const slash = value.lastIndexOf("/");
    const base = value.slice(0, slash + 1);
    const name = value.slice(slash + 1);
    const typed = name.toLowerCase();
    const path = resolvePath(base || ".", env);
    if (cachedDirectory?.path !== path) cachedDirectory = { path, listing: list(path) };
    const cached = cachedDirectory;
    try {
      const data = await cached.listing;
      if (edit !== revision) return;
      if (data.entries.some(entry => !entry.folder && entry.name === name)) {
        pickSource(value);
      }
      if (request !== completionRequest) return;
      const found = data.entries.filter(entry => entry.name.toLowerCase().startsWith(typed)
        && (entry.folder || entry.name !== name));
      if (!found.length) return;
      highlighted.set(0);
      suggestions.set(found);
    } catch {
      if (cachedDirectory === cached) cachedDirectory = undefined;
    }
  }

  function handleCompletionKey(key: string): boolean {
    const count = suggestions().length;
    if (!count) return false;
    switch (key) {
      case "up":
      case "down":
        highlighted.set((highlighted() + (key === "up" ? -1 : 1) + count) % count);
        return true;
      case "tab": completePath(); return true;
      case "escape": dismissCompletion(); return true;
      default: return false;
    }
  }

  async function visitFolder(path: string) {
    const request = ++listing;
    loadingFolder.set(true);
    pickerMessage.set("");
    try {
      const data = await list(path);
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
    resetDraft(path);
    pickSource(path);
    pickerOpen.set(false);
  }

  return {
    pickerOpen, directory, parentDirectory, prefix, page, pickerMessage, loadingFolder, matches,
    suggestions, highlighted, handleCompletionKey,
    draft, resetDraft, dismissCompletion, leavePath, editPath, visitFolder, openPicker, togglePath, choosePath,
  };
}

export type Paths = ReturnType<typeof createPaths>;
