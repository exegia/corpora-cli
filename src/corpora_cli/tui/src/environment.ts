// What `corpora tui` passes the app through its environment.
import process from "node:process";
import type { Environment } from "./commands";

export type SourceEntry = { name: string; size: number };

export type AppEnvironment = Environment & { files: SourceEntry[]; version: string };

function workspaceFiles(raw: string | undefined): SourceEntry[] {
  try {
    const rows = JSON.parse(raw || "[]");
    return Array.isArray(rows) ? rows.filter(row => row && typeof row.name === "string" && Number.isFinite(row.size)) : [];
  } catch {
    return [];
  }
}

export function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1048576).toFixed(1)} MiB`;
}

export function environment(): AppEnvironment {
  const env = process.env;
  return {
    version: env.CORPORA_TUI_VERSION || "",
    files: workspaceFiles(env.CORPORA_TUI_SOURCES),
    cwd: env.CORPORA_TUI_CWD ?? "",
    home: env.HOME ?? "",
    inRex: Boolean(env.REX_BLOCK || env.REX_SESSION),
  };
}
